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
"""Read the existing flowsheet structure without building any state properties."""

import re
from pyomo.environ import Block
from pyomo.network import Arc, Port
from idaes.core import (
    PhysicalParameterBlock,
    ReactionParameterBlock,
    UnitModelBlockData,
)
from .catalog import mapped_outlets
from .introspect import _type_id
from idaes_studio.contracts import StudioManifest
from idaes_studio.databank.epcsaft_store import provenance


def _references(value):
    if isinstance(value, dict):
        if "$ref" in value:
            return value["$ref"]
        return {k: _references(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_references(v) for v in value]
    return value


def _items(block, name):
    index = block.component(name) if block is not None else None
    return list(index) if index is not None else []


def _phase(block, name):
    phase = block.component(name)
    kind = next(
        (
            k
            for k in ("vapor", "liquid", "solid")
            if getattr(phase, f"is_{k}_phase", lambda: False)()
        ),
        "other",
    )
    phases = getattr(block.config, "phases", None)
    config = (phases.get(name) or {}) if hasattr(phases, "get") else {}
    eos = config.get("equation_of_state")
    option = (config.get("equation_of_state_options") or {}).get("type")
    label = {"PR": "peng_robinson", "SRK": "soave_redlich_kwong"}.get(
        getattr(option, "name", None)
    )
    if not label and eos:
        label = next(
            (
                k
                for k in ("ideal", "cubic", "helmholtz")
                if k in getattr(eos, "__name__", "").lower()
            ),
            "other",
        )
    if not label:
        package = _type_id(block).lower()
        if "iapws95" in package or "helmholtz" in package:
            label = "helmholtz"
        elif "ideal" in package or (
            "btx" in package
            and getattr(block.config, "activity_coeff_model", None) == "Ideal"
        ):
            label = "ideal"
    return dict(name=name, kind=kind, eos=label)


def _reactions(block):
    for kind in ("rate", "equilibrium"):
        for name in _items(block, kind + "_reaction_idx"):
            config = getattr(block.config, kind + "_reactions", None) or {}
            data = config.get(name) or {}
            stoich = data["stoichiometry"] if "stoichiometry" in data else {}
            yield dict(
                name=name,
                kind=kind,
                stoichiometry={f"{p}:{c}": v for (p, c), v in (stoich or {}).items()},
            )


def _inventory(fs, document):
    groups = (document.units, document.property_packages, document.reaction_packages)
    units, properties, reactions = [
        [(name, fs.component(name), spec) for name, spec in group.items()]
        for group in groups
    ]
    for block in fs.component_data_objects(Block, descend_into=False):
        name = block.local_name
        if any(name in group for group in groups):
            continue
        if isinstance(block, PhysicalParameterBlock):
            properties.append((name, block, None))
        elif isinstance(block, ReactionParameterBlock):
            reactions.append((name, block, None))
        elif (
            isinstance(block, UnitModelBlockData)
            or next(block.component_data_objects(Port, descend_into=False), None)
            is not None
        ):
            units.append((name, block, None))
    return units, properties, reactions


def _config(spec):
    if spec is None:
        return {}
    return _references(
        spec.config.get("$override", {} if "$ref" in spec.config else spec.config)
    )


def _package(block, spec, config, key):
    if spec is not None:
        return config.get(key)
    return getattr(
        getattr(getattr(block, "config", None), key, None), "local_name", None
    )


def build_manifest(model, document, rev, struct_hash) -> StudioManifest:
    fs = model.fs
    directions = {a.destination: "inlet" for a in document.arcs.values()}
    directions.update({a.source: "outlet" for a in document.arcs.values()})
    for arc in fs.component_data_objects(Arc, descend_into=False):
        for port, direction in zip(arc.ports, ("outlet", "inlet")):
            directions[port.name.removeprefix("fs.")] = direction
    unit_blocks, property_blocks, reaction_blocks = _inventory(fs, document)
    units = []
    for name, block, spec in unit_blocks:
        config = _config(spec)
        ports = []
        for port in block.component_data_objects(Port, descend_into=False):
            key = port.local_name
            direction = directions.get(f"{name}.{key}")
            if not direction:
                if key in (
                    config.get("inlet_list")
                    or getattr(getattr(block, "config", None), "inlet_list", None)
                    or []
                ):
                    direction = "inlet"
                elif key in (
                    config.get("outlet_list")
                    or getattr(getattr(block, "config", None), "outlet_list", None)
                    or []
                ) or key in mapped_outlets(block):
                    direction = "outlet"
                else:
                    direction = (
                        "inlet" if re.search("inlet|feed|^in_", key, re.I) else "outlet"
                    )
            ports.append(dict(name=key, direction=direction))
        energy = []
        for attr, kind in (("heat_duty", "heat"), ("work_mechanical", "work")):
            component = block.component(attr)
            if component is not None:
                var = next(iter(component.values()), None)
                if var is not None:
                    energy.append(
                        dict(
                            id=f"{name}.{attr}",
                            unit=name,
                            kind=kind,
                            variable=var.name,
                            target=var.name.removeprefix("fs."),
                        )
                    )
        units.append(
            dict(
                name=name,
                type_id=spec.type_id if spec else _type_id(block),
                ports=ports,
                energy=energy,
                config=config,
                property_package=_package(block, spec, config, "property_package"),
                reaction_package=_package(block, spec, config, "reaction_package"),
            )
        )
    engines = provenance(document)
    properties = []
    for name, block, spec in property_blocks:
        state = (
            getattr(block.config, "state_definition", None)
            if block is not None
            else None
        )
        properties.append(
            dict(
                name=name,
                type_id=spec.type_id if spec else _type_id(block),
                components=_items(block, "component_list"),
                phases=[_phase(block, p) for p in _items(block, "phase_list")],
                state_definition=getattr(state, "__name__", None),
                used_by=[u["name"] for u in units if u["property_package"] == name],
                provenance=engines.get(name),
            )
        )
    reactions = []
    for name, block, spec in reaction_blocks:
        config = _config(spec)
        reactions.append(
            dict(
                name=name,
                type_id=spec.type_id if spec else _type_id(block),
                property_package=_package(block, spec, config, "property_package"),
                reactions=list(_reactions(block)),
                used_by=[u["name"] for u in units if u["reaction_package"] == name],
            )
        )
    return StudioManifest(
        rev=rev,
        struct_hash=struct_hash,
        units=units,
        property_packages=properties,
        reaction_packages=reactions,
    )
