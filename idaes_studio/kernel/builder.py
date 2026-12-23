#################################################################################
# The Institute for the Design of Advanced Energy Systems Integrated Platform
# Framework (IDAES IP) was produced under the DOE Institute for the
# Design of Advanced Energy Systems (IDAES).
#
# Copyright (c) 2018-2026 by the software owners: The Regents of the
# University of California, through Lawrence Berkeley National Laboratory,
# National Technology & Engineering Solutions of Sandia, LLC, Carnegie Mellon
# University, West Virginia University Research Corporation, et al.
# All rights reserved.  Please see the files COPYRIGHT.md and LICENSE.md
# for full copyright and license information.
#################################################################################
"""Construct a complete topology before publishing it to a kernel session."""

from types import SimpleNamespace

from pyomo.environ import ConcreteModel, TransformationFactory
from pyomo.network import Arc, Port

from idaes.core import FlowsheetBlock, ProcessBlock
from idaes_studio.workspace import load_hooks, resolve_config, resolve_ref

from .origin import OriginTracker
from .own_scaling import add_record
from .specs import apply_specs, find_target


def build_structure(doc, project_dir, *, hooks=None):
    """Build the components, including arcs that add equations to the parent block.

    The specifications do not apply yet.
    """
    hooks = hooks if hooks is not None else load_hooks(project_dir)
    tracker = OriginTracker(project_dir)
    if hooks.build_model is not None:
        # The tracker enumerates components before and after construction.
        model = None
        root = SimpleNamespace(
            component_objects=lambda: (
                model.component_objects() if model is not None else ()
            )
        )
        with tracker.track(root):
            model = hooks.build_model()
            if not isinstance(model, ConcreteModel) or not isinstance(
                model.component("fs"), FlowsheetBlock
            ):
                raise TypeError(
                    "build_model() must return a ConcreteModel with a flowsheet named fs"
                )
    else:
        model = ConcreteModel()
        model.fs = FlowsheetBlock(dynamic=False)
    fs = model.fs
    model._studio_hooks = hooks
    model._studio_tracker = tracker
    # Palette additions may refer to packages supplied by the Python builder.
    bindings = {
        block.local_name: block
        for block in fs.component_objects(descend_into=False)
        if isinstance(block, ProcessBlock)
    }
    for group in (doc.property_packages, doc.reaction_packages, doc.units):
        for name, block in group.items():
            try:
                cls = resolve_ref(block.type_id, project_dir)
                if not isinstance(cls, type) or not issubclass(cls, ProcessBlock):
                    raise TypeError(f"Expected an IDAES ProcessBlock for {name}")
                config = resolve_config(block.config, project_dir, bindings=bindings)
                if cls.__module__.startswith("custom."):
                    with tracker.track(model):
                        fs.add_component(name, cls(**config))
                else:
                    fs.add_component(name, cls(**config))
            except Exception as exc:
                exc.failed_block = name
                raise
            bindings[name] = fs.component(name)

    for name, arc in doc.arcs.items():
        ports = [find_target(model, path) for path in (arc.source, arc.destination)]
        if any(port.ctype is not Port for port in ports):
            raise ValueError(f"Arc {name} requires two ports")
        fs.add_component(name, Arc(source=ports[0], destination=ports[1]))
    TransformationFactory("network.expand_arcs").apply_to(model)
    if hooks.post_build is not None:
        tracker.run(model, hooks.post_build)
        if next(model.component_data_objects(Arc, active=True), None) is not None:
            TransformationFactory("network.expand_arcs").apply_to(model)
    tracker.run(model, model._studio_hooks.custom_constraints)
    return model


def build_model(doc, project_dir, *, hooks=None):
    """Build the components and apply the specifications."""
    model = build_structure(doc, project_dir, hooks=hooks)
    apply_specs(model, doc, initial=True)
    add_record(model)
    # Whether the values come from an earlier solution.
    model._studio_solved = False
    return model
