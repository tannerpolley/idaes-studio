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

from pyomo.environ import ConcreteModel, TransformationFactory
from pyomo.network import Arc, Port

from idaes.core import FlowsheetBlock, ProcessBlock
from idaes.studio.workspace import load_hooks, resolve_config, resolve_ref

from .origin import OriginTracker
from .specs import apply_specs, find_target


def build_model(doc, project_dir, *, hooks=None):
    """Build once, including arcs that introduce equations on the parent block."""
    model = ConcreteModel()
    model.fs = fs = FlowsheetBlock(dynamic=False)
    model._studio_hooks = hooks if hooks is not None else load_hooks(project_dir)
    model._studio_tracker = tracker = OriginTracker(project_dir)
    bindings = {}
    for group in (doc.property_packages, doc.reaction_packages, doc.units):
        for name, block in group.items():
            cls = resolve_ref(block.type_id, project_dir)
            if not isinstance(cls, type) or not issubclass(cls, ProcessBlock):
                raise TypeError(f"Expected an IDAES ProcessBlock for {name}")
            config = resolve_config(block.config, project_dir, bindings=bindings)
            if cls.__module__.startswith("custom."):
                with tracker.track(model):
                    fs.add_component(name, cls(**config))
            else:
                fs.add_component(name, cls(**config))
            bindings[name] = fs.component(name)

    for name, arc in doc.arcs.items():
        ports = [find_target(model, path) for path in (arc.source, arc.destination)]
        if any(port.ctype is not Port for port in ports):
            raise ValueError(f"Arc {name} requires two ports")
        fs.add_component(name, Arc(source=ports[0], destination=ports[1]))
    TransformationFactory("network.expand_arcs").apply_to(model)
    tracker.run(model, model._studio_hooks.post_build)
    tracker.run(model, model._studio_hooks.custom_constraints)
    apply_specs(model, doc, initial=True)
    return model
