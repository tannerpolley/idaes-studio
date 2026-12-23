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
"""Check lookups against both the active corpus and the fixed small subset."""

import pytest

from idaes_studio.databank import store

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("mini", [False, True])
def test_lookup(mini, mini_data, monkeypatch):
    if mini:
        monkeypatch.setenv("IDAES_STUDIO_DATABANK_DIR", str(mini_data))
        assert store.search().total == 11
        assert store.get_bip("peng_robinson", "toluene", "benzene")["kij"] == 0
    info = store.info()
    assert info.version == store.DATABANK_VERSION
    assert all(
        s.url.startswith("https://") and " " not in s.url and s.license
        for s in info.sources
    )
    assert {x.id for x in info.helmholtz_fluids} == set(store.HELMHOLTZ_FLUIDS)
    water = store.get_compound("water")
    for q in ("WATER", "7732-18-5", "h2o", water.aliases[0]):
        assert any(c.id == "water" for c in store.search(q, "Water").items)
    assert any(c.id == "carbon_dioxide" for c in store.search("carbon_dioxide").items)
    assert store.get_compound("missing") is None
    assert any(
        p.label == "Molar mass"
        and p.value == pytest.approx(0.018015, abs=1e-6)
        and p.units == "kg/mol"
        for p in water.properties
    )
    assert any(p.derived for p in water.properties)
    assert store.get_bip("nrtl", "water", "ethanol")["b_ij"] == pytest.approx(-29.16665)
    page = store.search(family="Aromatics", limit=2)
    assert (
        page.total >= 2
        and store.search(family="Aromatics", offset=1, limit=1).items == page.items[1:]
    )


def test_method_catalog():
    methods = {m.id: m for m in store.methods()}
    assert len(methods) == 10
    for key in ("coolprop", "reaktoro"):
        m = methods[key]
        assert not m.selectable
        assert m.reason == (
            "Detected; ready-made packages for this backend are not provided yet"
            if m.available
            else "Not installed"
        )
    m = methods["epc_saft"]
    assert m.selectable == (m.reason is None) and (m.available or m.reason)
    assert m.states == ["FTPx", "FcTP"] and m.bip_fields == ["kij"]
    assert methods["srk"].bip_fields == ["kij"]
    assert methods["iapws95"].states == ["PH", "TPx"]
