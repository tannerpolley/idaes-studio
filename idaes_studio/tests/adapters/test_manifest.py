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
"""Inspect live HDA packages and verify projected energy references."""

from pathlib import Path

import pytest
from idaes.models.unit_models.flash import FlashData
from idaes.models.properties.modular_properties.eos.ceos import cubic_roots_available
from idaes_studio.adapters.manifest import build_manifest
from idaes_studio.kernel.session import KernelSession
from idaes_studio.contracts import PatchRequest
from idaes_studio.workspace import (
    FlowsheetDocument,
    export_python,
    init_project,
    save_flowsheet_atomic,
)

FLASH = "idaes.models.unit_models.flash:Flash"


def reopened(root, document):
    """Return the session of a saved project after a second opening."""
    save_flowsheet_atomic(root, document)
    first = KernelSession(root)
    result = first.apply_patch(
        PatchRequest(
            expected_rev=0,
            dry_run=False,
            ops=[dict(op="update_canvas_layout", layout={"saved": True})],
        )
    )
    assert result.ok, result
    session = KernelSession(root)
    assert session.document.canvas["saved"]
    return session


def directions(session):
    manifest = build_manifest(session.model, session.document, 0, session.struct_hash)
    return {u.name: {p.name: p.direction for p in u.ports} for u in manifest.units}


@pytest.mark.component
def test_mapped_outlets_come_before_name_guesses(mapped_project):
    kind = "custom.mapped:Mapped"
    names = {"phase_outlet_map": {"Liq": "feed_liq", "Vap": "water"}}
    session = reopened(
        mapped_project,
        FlowsheetDocument(
            units={
                "default": dict(type_id=kind),
                "named": dict(type_id=kind, config=names),
                "declared": dict(
                    type_id=kind, config={**names, "inlet_list": ["feed_liq"]}
                ),
                "source": dict(type_id=kind),
                "target": dict(type_id=kind, config=names),
            },
            # A connection decides the direction, whatever the map says.
            arcs={"link": dict(source="source.outlet", destination="target.feed_liq")},
        ),
    )
    ports = directions(session)
    guessed = {"inlet": "inlet", "feed_side": "inlet", "outlet": "outlet"}
    assert ports["default"] == {**guessed, "feed_liq": "outlet", "feed": "outlet"}
    assert ports["named"] == {**guessed, "feed_liq": "outlet", "water": "outlet"}
    assert ports["declared"]["feed_liq"] == "inlet"
    assert ports["target"]["feed_liq"] == "inlet"


@pytest.mark.component
@pytest.mark.skipif(
    "phase_outlet_map" not in FlashData.CONFIG,
    reason="Requires an IDAES Flash with phase_outlet_map",
)
@pytest.mark.parametrize("liquid", ["feed_liq", "water"])
def test_flash_mapped_outlets(studio_project_dir, liquid):
    root = studio_project_dir
    mapping = {"Liq": liquid, "Vap": "steam"}
    package = {"property_package": {"$ref": "thermo"}}
    session = reopened(
        root,
        FlowsheetDocument(
            property_packages={
                "thermo": dict(
                    type_id="idaes.models.properties.modular_properties.base"
                    ".generic_property:GenericParameterBlock",
                    config={
                        "$databank": dict(
                            method="ideal", components=["benzene", "toluene"]
                        )
                    },
                )
            },
            units={
                "flash": dict(
                    type_id=FLASH, config={**package, "phase_outlet_map": mapping}
                ),
                "heater": dict(
                    type_id="idaes.models.unit_models.heater:Heater", config=package
                ),
            },
        ),
    )
    expected = {"inlet": "inlet", liquid: "outlet", "steam": "outlet"}
    assert directions(session)["flash"] == expected
    link = dict(source=f"flash.{liquid}", destination="heater.inlet")
    result = session.apply_patch(
        PatchRequest(
            expected_rev=0,
            dry_run=False,
            ops=[dict(op="add_arc", name="link", **link)],
        )
    )
    assert result.ok, result
    session = KernelSession(root)
    assert session.model.fs.link.source is session.model.fs.flash.component(liquid)
    assert directions(session)["flash"] == expected

    source = Path(export_python(root).path).read_text()
    scope = {"__name__": "exported", "__file__": str(root / "export_flowsheet.py")}
    exec(compile(source, "export_flowsheet.py", "exec"), scope)
    fs = scope["build_model"]().fs
    assert fs.flash.config.phase_outlet_map == mapping
    assert fs.link.source is fs.flash.component(liquid)


@pytest.mark.component
@pytest.mark.skipif(not cubic_roots_available(), reason="Requires IDAES cubic roots")
def test_manifest(tmp_path):
    project = tmp_path / "hda"
    init_project(project, template="hda_membrane")
    session = KernelSession(project)
    model = session.model
    before = list(map(id, model.component_objects()))
    manifest = build_manifest(model, session.document, 0, session.struct_hash)
    assert before == list(map(id, model.component_objects()))
    gas = manifest.property_packages[0]
    assert gas.components == ["benzene", "toluene", "hydrogen", "methane"]
    assert gas.state_definition == "FcTP"
    assert [(p.kind, p.eos) for p in gas.phases] == [("vapor", "peng_robinson")]
    assert gas.used_by == [
        k
        for k, v in session.document.units.items()
        if v.config["property_package"]["$ref"] == "gas"
    ]
    reaction = manifest.reaction_packages[0]
    assert reaction.used_by == ["R101"] and reaction.property_package == "gas"
    assert reaction.reactions[0].stoichiometry["Vap:toluene"] == -1
    ports = {f"{u.name}.{p.name}": p.direction for u in manifest.units for p in u.ports}
    for arc in session.document.arcs.values():
        assert ports[arc.source] == "outlet" and ports[arc.destination] == "inlet"
    energy = [e for u in manifest.units for e in u.energy]
    assert len(energy) == 6
    variables = {v.name for v in session.projection.variables}
    assert all(e.variable in variables for e in energy)
    ops = []
    for e in energy:
        ops.extend(
            [
                dict(op="set_spec", target=e.target, value=0),
                dict(op="unfix_spec", target=e.target),
            ]
        )
    assert session.apply_patch(PatchRequest(expected_rev=0, dry_run=True, ops=ops)).ok
