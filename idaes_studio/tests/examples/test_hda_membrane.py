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
"""Check the standalone membrane, then the three coupled HDA demonstrations."""

import json

import pytest
from pyomo.contrib.pynumero.asl import AmplInterface
from pyomo.contrib.solver.solvers.ipopt import Ipopt
from pyomo.environ import value
from pyomo.network import Arc
from pyomo.util.check_units import assert_units_consistent

from idaes.core import UnitModelBlockData
from idaes.core.scaling import get_scaling_factor
from idaes.core.util.model_statistics import degrees_of_freedom
from idaes.models.properties.modular_properties.eos.ceos import cubic_roots_available

pytest.importorskip("yaml")
from idaes.studio.examples.hda_membrane import reference_flowsheet as ref

pytestmark = pytest.mark.skipif(
    not cubic_roots_available(), reason="Requires IDAES cubic roots"
)
requires_solver = pytest.mark.skipif(
    not Ipopt().available() or not AmplInterface.available(),
    reason="Requires IPOPT and PyNumero ASL",
)


@pytest.mark.unit
def test_membrane_transport_and_units():
    m = ref.standalone_membrane()
    b = m.fs.MEM101
    assert degrees_of_freedom(m) == 0
    assert_units_consistent(m)
    assert get_scaling_factor(b.area) > 0
    assert get_scaling_factor(b.energy_balance[0]) > 0
    # Vary both partial pressures and area independently of a solver.
    b.retentate_state[0].pressure.set_value(6e5)
    b.retentate_state[0].mole_frac_comp["hydrogen"].set_value(0.4)
    b.permeate_state[0].mole_frac_comp["hydrogen"].set_value(0.9)
    assert value(b.flux[0, "hydrogen"]) == pytest.approx(
        1.5e-7 * (0.4 * 6e5 - 0.9 * 1e5)
    )
    original = value(b.transport[0, "hydrogen"].body)
    b.area.fix(15)
    assert value(b.transport[0, "hydrogen"].body) - original == pytest.approx(
        -5 * 0.0225
    )


@pytest.mark.component
@requires_solver
def test_membrane_separation():
    stage = ref.verify_membrane()
    assert stage["permeate_h2_fraction"] > 0.9
    assert 0 < stage["permeate_h2_mol_s"] < 0.8
    assert stage["max_component_error_mol_s"] < 1e-8
    assert stage["energy_error_W"] < 1e-8


@pytest.fixture(scope="module")
def acts():
    m = ref.build_model()
    units = [
        unit
        for unit in m.fs.component_objects(descend_into=False)
        if isinstance(unit, UnitModelBlockData)
    ]
    assert len(units) == 13
    assert len(list(m.fs.component_objects(Arc, descend_into=False))) == 13
    return {"act1": ref.act_one(m), "act2": ref.act_two(m), "act3": ref.act_three(m)}


@pytest.mark.integration
@requires_solver
def test_base_case(acts):
    base = acts["act1"]
    assert base["dof"] == 0
    assert base["mass_relative"] < 1e-8
    assert base["energy_relative"] < 1e-8
    assert base["max_scaled_residual"] < 1e-8
    assert base["bypass_max_scaled_residual"] < 1e-8
    assert 0 < base["h2_loss_mol_s"] < base["bypass_h2_loss_mol_s"]


@pytest.mark.integration
@requires_solver
def test_spec_flips(acts):
    flips = acts["act2"]
    assert flips["open_dof"] == 1
    assert flips["underconstrained_blocks"] == 1
    assert flips["mixer_underconstrained"]
    for step in ("rate_flip", "purge_flip"):
        result = flips[step]
        assert result["dof"] == 0
        assert result["max_scaled_residual"] < 1e-6
        assert result["benzene_mol_s"] == pytest.approx(
            1.2 * acts["act1"]["benzene_mol_s"], rel=1e-6
        )
    assert flips["purge_flip"]["recycle_ch4"] == pytest.approx(0.45)
    assert flips["purge_flip"]["split"] != pytest.approx(0.35)


@pytest.mark.integration
@requires_solver
def test_optimization_and_kkt(acts):
    opt = acts["act3"]
    assert opt["dof"] == len(opt["decisions"]) == 6
    assert opt["annual_profit"] > acts["act1"]["annual_profit"]
    assert opt["benzene_purity"] >= 0.80
    assert opt["benzene_mol_s"] >= 0.50
    assert opt["max_scaled_residual"] < 1e-6
    kkt = opt["kkt"]
    assert opt["h2_loss_mol_s"] == pytest.approx(kkt["cap_mol_s"], abs=1e-6)
    assert kkt["dual"] > 0
    assert kkt["dual"] == pytest.approx(kkt["centered_difference"], rel=0.05)


@pytest.mark.integration
@requires_solver
def test_pareto(acts):
    curve = acts["act3"]["pareto"]
    assert len(curve) == 8
    for point in curve:
        assert point["max_scaled_residual"] < 1e-6
        assert point["h2_loss_mol_s"] <= point["cap_mol_s"] + 1e-6
    for previous, current in zip(curve, curve[1:]):
        assert previous["h2_loss_mol_s"] > current["h2_loss_mol_s"]
        assert previous["annual_profit"] >= current["annual_profit"]


@pytest.mark.integration
@requires_solver
def test_unattainable_loss(acts):
    negative = acts["act3"]["negative"]
    assert negative["termination"] == "locallyInfeasible"
    assert negative["proven_minimum_mol_s"] > negative["cap_mol_s"]
    assert negative["last_iterate_loss_mol_s"] >= negative["proven_minimum_mol_s"]
    assert negative["max_scaled_violation"] >= negative["minimum_violation_mol_s"]


@pytest.mark.integration
@requires_solver
def test_reference_parity(acts):
    expected = json.loads(
        (ref.HERE / "reference_results.json").read_text(encoding="utf-8")
    )
    for name in ("act1", "act3"):
        for key in (
            "annual_profit",
            "benzene_mol_s",
            "benzene_purity",
            "h2_loss_mol_s",
        ):
            assert acts[name][key] == pytest.approx(expected[name][key], rel=1e-6)
    for step in ("rate_flip", "purge_flip"):
        assert acts["act2"][step]["toluene_mol_s"] == pytest.approx(
            expected["act2"][step]["toluene_mol_s"], rel=1e-6
        )
    assert acts["act3"]["decisions"] == pytest.approx(
        expected["act3"]["decisions"], rel=1e-6
    )
    assert [p["annual_profit"] for p in acts["act3"]["pareto"]] == pytest.approx(
        [p["annual_profit"] for p in expected["act3"]["pareto"]], rel=1e-6
    )
