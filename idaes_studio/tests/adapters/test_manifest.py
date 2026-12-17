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

import pytest
from idaes.models.properties.modular_properties.eos.ceos import cubic_roots_available
from idaes.studio.adapters.manifest import build_manifest
from idaes.studio.kernel.session import KernelSession
from idaes.studio.contracts import PatchRequest
from idaes.studio.workspace import init_project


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
