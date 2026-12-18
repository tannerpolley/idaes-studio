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
import pytest
from pydantic import ValidationError

from idaes_studio.databank import store, validate_package
from idaes_studio.databank.contracts import PackageSpec
from idaes_studio.databank.expand import expand

pytestmark = pytest.mark.unit
PAIR = ["ethanol", "water"]


@pytest.mark.parametrize(
    "bad",
    [
        dict(components=[]),
        dict(components=["water", "water"]),
        dict(method="iapws95"),
        dict(method="helmholtz", components=["benzene"]),
        dict(state="PH"),
        dict(bounds={"volume": [1, 2, 3]}),
        dict(bips=[dict(pair=["water", "water"], alpha=0.1)]),
        dict(bips=[dict(pair=["water", "methanol"], alpha=0.1)]),
        dict(bips=[dict(pair=PAIR, kij=0.05)]),
        dict(method="ideal", bips=[dict(pair=PAIR, a_ij=0.1)]),
        dict(method="uniquac", bips=[dict(pair=PAIR, alpha=0.1)]),
        dict(method="peng_robinson", bips=[dict(pair=PAIR, kij=float("inf"))]),
    ],
)
def test_closed_contract(bad):
    with pytest.raises(ValidationError):
        PackageSpec.model_validate({"method": "nrtl", "components": PAIR, **bad})


def test_oriented_overrides():
    spec = PackageSpec(
        method="nrtl", components=PAIR, bips=[dict(pair=PAIR[::-1], b_ij=33, a_ji=1.1)]
    )
    result = validate_package(spec)
    assert result.ok and result.spec.version == store.DATABANK_VERSION
    (row,) = result.bips
    assert (
        row.pair == tuple(PAIR)
        and row.cells["b_ji"].value == 33
        and row.cells["a_ij"].value == 1.1
    )
    assert (
        row.cells["b_ji"].origin == "override"
        and row.cells["alpha"].origin == "databank"
    )
    params = expand(result.spec).tree["parameter_data"]
    assert params["NRTL_b"]["water", "ethanol"] == 33
    assert params["NRTL_b"]["ethanol", "water"] == pytest.approx(-29.16665)
    assert (
        params["NRTL_alpha"]["water", "ethanol"]
        == params["NRTL_alpha"]["ethanol", "water"]
        == 0.2937
    )


def test_defaults():
    result = validate_package(dict(method="srk", components=PAIR))
    assert result.ok and result.bips[0].cells["kij"].origin == "default"
    assert result.bounds.pressure == (5e4, 1e5, 1e7)
    assert result.bounds.temperature == (50, 300, 1000)
    assert result.spec.state == "FTPx"
    assert result.spec.bips == []
    result = validate_package(
        dict(method="ideal", components=["water", "nitrogen", "ethanol"])
    )
    assert result.ok and result.gas_only == ["nitrogen"]
    assert result.bounds.temperature == (
        276.5,
        300,
        store.compound_data("water")["tb"]["value"] + 50,
    )
    assert any(
        i.code == "RANGE_OUTSIDE_VALIDITY"
        and i.severity == "warning"
        and "water" in i.components
        for i in result.issues
    )
    assert result.issues[0].severity == "info"
    assert not validate_package(
        dict(method="ideal", phases="L", components=["nitrogen"])
    ).ok
    assert validate_package(
        dict(method="ideal", phases="V", components=["nitrogen"])
    ).ok


def test_missing_method_data(monkeypatch):
    water = store.compound_data("water").copy()
    water.pop("uniquac")
    water.pop("omega")
    monkeypatch.setattr(store, "compound_data", lambda key: water)
    for method in ("uniquac", "peng_robinson"):
        result = validate_package(dict(method=method, components=["water"]))
        assert not result.ok and result.issues[0].code == "METHOD_NOT_APPLICABLE"


def test_helmholtz():
    result = validate_package(dict(method="helmholtz", components=["difluoromethane"]))
    assert result.bounds is None and result.spec.state == "PH"
    assert expand(result.spec).tree["pure_component"] == "r32"


def test_zero_flow_start():
    # FTPx computes its default scaling factor as 1 / nominal flow.
    result = validate_package(
        {"method": "ideal", "components": ["water"], "bounds": {"flow": [0, 0, 10]}}
    )
    assert not result.ok and result.issues[0].code == "RANGE_EMPTY"


def test_cubic_phase_requirements():
    spec = dict(
        method="peng_robinson", components=["hydrogen", "methane", "benzene", "toluene"]
    )
    result = validate_package(dict(spec, phases="VL"))
    assert not result.ok and result.issues[0].code == "METHOD_NOT_APPLICABLE"
    for phases in ("V", "L"):
        assert validate_package(dict(spec, phases=phases)).ok


def test_aromatic_temperature_bounds():
    result = validate_package(dict(method="ideal", components=["benzene", "toluene"]))
    assert result.ok
    assert (
        result.bounds.temperature[2]
        >= store.compound_data("toluene")["tb"]["value"] + 50
    )
