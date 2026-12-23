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
"""Structural and numerical reports, including optional solver-backed checks."""

import json
import subprocess
import sys

import pytest
import pyomo.environ as pyo
from pyomo.network import Arc, Port
from pyomo.contrib.pynumero.interfaces.external_grey_box import ExternalGreyBoxBlock
from pyomo.contrib.pynumero.asl import AmplInterface

pytest.importorskip("fastapi")

from idaes.core import LiquidPhase, VaporPhase
from idaes_studio.adapters.diagnostics import run_diagnostics


@pytest.mark.unit
def test_opposing_blocks_even_when_square():
    m = pyo.ConcreteModel()
    m.fs = pyo.Block()
    m.fs.U = u = pyo.Block()
    m.fs.O = o = pyo.Block()
    m.fs.S = s = pyo.Block()
    u.x = pyo.Var(initialize=1)
    u.y = pyo.Var(initialize=2)
    u.balance = pyo.Constraint(expr=u.x + u.y == 3)
    o.z = pyo.Var(bounds=(0, None), initialize=0)
    o.spec1 = pyo.Constraint(expr=o.z == 1)
    o.spec2 = pyo.Constraint(expr=o.z == 2)
    s.w = pyo.Var(initialize=3)
    s.eq = pyo.Constraint(expr=s.w == 3)
    report = run_diagnostics(m, checks=["structural"])
    assert report.dof == 0
    assert set(report.dm.underconstrained[0].variables) == {"fs.U.x", "fs.U.y"}
    assert set(report.dm.overconstrained[0].equations) == {"fs.O.spec1", "fs.O.spec2"}
    assert report.dm.square[0].variables == ["fs.S.w"]
    assert report.dm.well_constrained == report.dm.square
    assert "fs.U.balance" in report.unit_overlays["U"].uc
    assert "fs.O.spec1" in report.unit_overlays["O"].oc
    assert report.unit_overlays["O"].active_bounds == ["fs.O.z"]
    assert report.unit_overlays["O"].max_residual == 2
    assert any("Structural singularity" in w.message for w in report.warnings)


@pytest.mark.unit
def test_expanded_arc_maps_to_pfd_id():
    m = pyo.ConcreteModel()
    m.fs = pyo.Block()
    for name in ("A", "B"):
        unit = pyo.Block()
        setattr(m.fs, name, unit)
        unit.x = pyo.Var(initialize=1)
        unit.p = Port(initialize={"x": unit.x})
    m.fs.S01 = Arc(source=m.fs.A.p, destination=m.fs.B.p)
    pyo.TransformationFactory("network.expand_arcs").apply_to(m)
    report = run_diagnostics(m, checks=["dm"])
    assert report.dof == 1
    assert report.arc_overlays["S01"].uc == ["fs.S01_expanded.x_equality"]
    assert report.unit_overlays["A"].uc == ["fs.A.x"]
    assert report.unit_overlays["B"].uc == ["fs.B.x"]


@pytest.mark.unit
def test_unsupported_grey_box():
    m = pyo.ConcreteModel()
    m.surrogate = ExternalGreyBoxBlock()
    report = run_diagnostics(m)
    assert report.unsupported[0].name == "surrogate"
    assert report.unsupported[0].type_id.endswith(":ExternalGreyBoxBlock")
    assert report.dm is None


@pytest.mark.unit
def test_unsupported_grey_box_still_discloses_fixed_out_of_bounds():
    from idaes_studio.limits import FIXED_OUT_OF_BOUNDS_CODE

    m = pyo.ConcreteModel()
    m.surrogate = ExternalGreyBoxBlock()
    m.p = pyo.Var(initialize=150, bounds=(29, 100), units=pyo.units.kPa)
    m.p.fix()

    report = run_diagnostics(m)
    assert report.unsupported[0].name == "surrogate"
    assert report.dm is None
    oob = [w for w in report.warnings if w.code == FIXED_OUT_OF_BOUNDS_CODE]
    assert len(oob) == 1
    assert oob[0].components == ["p"]
    assert oob[0].message == "p is fixed at 150 kPa, above its upper limit of 100 kPa."


@pytest.mark.component
@pytest.mark.skipif(not AmplInterface.available(), reason="PyNumero ASL required")
@pytest.mark.skipif(
    not pyo.SolverFactory("cbc").available(False), reason="CBC required"
)
def test_degenerate_set_and_singular_jacobian():
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=1)
    m.y = pyo.Var(initialize=2)
    m.first = pyo.Constraint(expr=m.x + m.y == 3)
    m.second = pyo.Constraint(expr=2 * m.x + 2 * m.y == 6)
    report = run_diagnostics(
        m, checks=["numerical", "svd", "jacobian_cond", "degeneracy"]
    )
    assert not [w for w in report.warnings if w.code.endswith("_failed")]
    assert any("parallel" in w.message for w in report.warnings)
    assert report.jacobian.singular and report.jacobian.condition_number is None
    assert report.svd.singular_values[0] < 1e-12
    assert set(report.svd.near_singular[0].variables) == {"x", "y"}
    (ids,) = report.degeneracy_sets
    assert set(ids.equations) == {"first", "second"}
    assert abs(ids.multipliers["first"]) > 0
    assert ids.multipliers["first"] + 2 * ids.multipliers["second"] == pytest.approx(0)
    assert report.model_dump_json()


@pytest.mark.component
@pytest.mark.skipif(not AmplInterface.available(), reason="PyNumero ASL required")
def test_vapor_only_dew_is_separate_from_real_bound_warning():
    m = pyo.ConcreteModel()
    m.params = pyo.Block()
    m.params.Vap = VaporPhase()
    m.params.Liq = LiquidPhase()
    m.params.get_phase = m.params.component
    m.phase_component_set = {("Vap", "H2"), ("Vap", "BT"), ("Liq", "BT")}
    m._mole_frac_tdew = pyo.Var(
        ["Vap"], ["Liq"], ["H2", "BT"], initialize=0, bounds=(0, None)
    )
    m.eq = pyo.Constraint(
        ["H2", "BT"], rule=lambda b, j: b._mole_frac_tdew["Vap", "Liq", j] == 0
    )
    report = run_diagnostics(m, checks=["numerical", "jacobian"])
    assert report.jacobian.condition_number == pytest.approx(2)
    assert report.known_benign[0].components == ["_mole_frac_tdew[Vap,Liq,H2]"]
    assert report.warnings[0].components == ["_mole_frac_tdew[Vap,Liq,BT]"]


# AMPL's library can end the process here, so the model lives in a child.
UNDEFINED_DERIVATIVES = """
import json
import pyomo.environ as pyo
from pyomo.gdp import Disjunction
from idaes_studio.adapters.diagnostics import run_diagnostics

def report(m):
    checks = ["structural", "numerical", "scaling", "svd", "jacobian", "degeneracy"]
    data = run_diagnostics(m, checks=checks).model_dump(mode="json")
    return data, [o.name for o in m.component_objects(pyo.Objective)]

one = pyo.ConcreteModel()
one.F = pyo.Var(initialize=0)
one.D = pyo.Var(initialize=4)
one.T = pyo.Var(initialize=9, bounds=(0, 5))
one.dry = pyo.Constraint(expr=one.F == 0)
one.drag = pyo.Constraint(expr=one.D == 100 * one.F**1.5)
one.temperature = pyo.Constraint(expr=one.T == 9)

many = pyo.ConcreteModel()
many.x = pyo.Var(range(40), initialize=lambda m, i: i % 3)
many.y = pyo.Var(range(40), initialize=1)
many.eq = pyo.Constraint(range(40), rule=lambda m, i: m.y[i] == m.x[i] ** 1.5)

# The equations are fine here. Only the cost in the objective is undefined.
cost = pyo.ConcreteModel()
cost.F = pyo.Var(initialize=0)
cost.D = pyo.Var(initialize=1)
cost.feed = pyo.Constraint(expr=cost.F == 0)
cost.drag = pyo.Constraint(expr=cost.D == 4 * cost.F**2 + 1)
cost.capital = pyo.Expression(expr=1000 * cost.F**0.6)
cost.total = pyo.Objective(expr=cost.capital + cost.D)

# The NL writer refuses this model, so the binary must never reach PyNumero.
gdp = pyo.ConcreteModel()
gdp.x = pyo.Var(initialize=1, bounds=(0, 9))
gdp.b = pyo.Var(domain=pyo.Binary, initialize=1)
gdp.link = pyo.Constraint(expr=gdp.x == gdp.b)
gdp.choice = Disjunction(expr=[gdp.x >= 1, gdp.x <= 0])
print(json.dumps([report(m) for m in (one, many, cost, gdp)]))
"""


@pytest.mark.component
@pytest.mark.skipif(not AmplInterface.available(), reason="PyNumero ASL required")
def test_undefined_derivatives_leave_a_report_and_a_live_process():
    run = subprocess.run(
        [sys.executable, "-c", UNDEFINED_DERIVATIVES],
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert run.returncode == 0, run.stderr
    reports = json.loads(run.stdout.splitlines()[-1])
    (one, one_objectives), (many, many_objectives) = reports[:2]
    (cost, cost_objectives), (gdp, _) = reports[2:]
    assert one_objectives == many_objectives == []
    warnings = {w["code"]: w for w in one["warnings"]}
    assert warnings["undefined_derivatives"]["components"] == ["drag"]
    assert warnings["bounds"]["components"] == ["T"]
    assert "1 Constraint with large residuals" in warnings["numerical"]["message"]
    assert one["scaling"]["large_residuals"] == [{"name": "drag", "value": 4}]
    assert one["dm"]["square"]
    assert {c for c in warnings if c.endswith("_failed")} == {
        f"{c}_failed" for c in ("numerical", "scaling", "svd", "jacobian", "degeneracy")
    }
    # 14 of the 40 equations are undefined. The list stops at 10 and says so.
    (cut,) = [w for w in many["warnings"] if w["code"] == "undefined_derivatives"]
    assert cut["components"] == [f"eq[{i}]" for i in range(0, 30, 3)]
    assert "first 10" in cut["message"]
    (named,) = [w for w in cost["warnings"] if w["code"] == "undefined_derivatives"]
    assert named["components"] == cost_objectives == ["total"]
    codes = {w["code"] for w in gdp["warnings"]}
    assert "numerical_failed" in codes and "undefined_derivatives" not in codes


@pytest.mark.component
@pytest.mark.skipif(not AmplInterface.available(), reason="PyNumero ASL required")
def test_fractional_power_at_a_positive_value_runs_every_check():
    m = pyo.ConcreteModel()
    m.F = pyo.Var(initialize=0.25)
    m.D = pyo.Var(initialize=12.5)
    m.flow = pyo.Constraint(expr=m.F == 0.25)
    m.drag = pyo.Constraint(expr=m.D == 100 * m.F**1.5)
    report = run_diagnostics(m, checks=["numerical", "scaling", "svd", "jacobian"])
    assert report.warnings == []
    # J = [[1, 0], [-75, 1]], so |J|^2 = |inv(J)|^2 = 5627 and det(J) = 1.
    assert report.jacobian.condition_number == pytest.approx(5627)
    assert report.svd.singular_values == pytest.approx([5627**-0.5], rel=1e-6)
    assert report.scaling.badly_scaled_constraints == []


@pytest.mark.unit
def test_fixed_out_of_bounds_on_light_dm_check(monkeypatch):
    from idaes_studio.adapters import diagnostics
    from idaes_studio.limits import FIXED_OUT_OF_BOUNDS_CODE

    def forbid(*args, **kwargs):
        raise AssertionError("Heavy diagnostic check must not run on checks=['dm']")

    monkeypatch.setattr(diagnostics, "DiagnosticsToolbox", forbid)
    monkeypatch.setattr(diagnostics, "PyomoNLP", forbid)

    m = pyo.ConcreteModel()
    m.fs = pyo.Block()
    m.fs.p_high = pyo.Var(initialize=150, bounds=(29, 100), units=pyo.units.kPa)
    m.fs.p_high.fix()
    m.fs.p_low = pyo.Var(initialize=-5, bounds=(29, 100), units=pyo.units.kPa)
    m.fs.p_low.fix()
    # Exactly at upper bound: valid active bound -> 0 warnings.
    m.fs.at_ub = pyo.Var(initialize=100, bounds=(29, 100), units=pyo.units.kPa)
    m.fs.at_ub.fix()
    # Unit conversion rounding: 0.29 bar -> 28.999999999999996 kPa vs 29 kPa -> 0 warnings.
    m.fs.rounded = pyo.Var(
        initialize=28.999999999999996, bounds=(29, 100), units=pyo.units.kPa
    )
    m.fs.rounded.fix()
    # Unfixed guess outside bounds -> 0 fixed_out_of_bounds warnings.
    m.fs.guess = pyo.Var(initialize=-10, bounds=(0, 50), units=pyo.units.kPa)
    m.fs.eq = pyo.Constraint(expr=m.fs.guess == m.fs.p_high + m.fs.p_low)

    report = run_diagnostics(m, checks=["dm"])
    oob = [w for w in report.warnings if w.code == FIXED_OUT_OF_BOUNDS_CODE]
    assert len(oob) == 2
    by_comp = {w.components[0]: w.message for w in oob}
    assert by_comp == {
        "fs.p_high": "fs.p_high is fixed at 150 kPa, above its upper limit of 100 kPa.",
        "fs.p_low": "fs.p_low is fixed at -5 kPa, below its lower limit of 29 kPa.",
    }


@pytest.mark.component
@pytest.mark.skipif(not AmplInterface.available(), reason="PyNumero ASL required")
def test_fixed_out_of_bounds_reported_alongside_unavailable_diagnostics():
    from idaes_studio.limits import FIXED_OUT_OF_BOUNDS_CODE

    m = pyo.ConcreteModel()
    m.fs = pyo.Block()
    m.fs.p1 = pyo.Var(initialize=150, bounds=(29, 100), units=pyo.units.kPa)
    m.fs.p2 = pyo.Var(initialize=-5, bounds=(29, 100), units=pyo.units.kPa)
    m.fs.z = pyo.Var(initialize=50, units=pyo.units.kPa)
    m.fs.p1.fix()
    m.fs.p2.fix()
    m.fs.eq = pyo.Constraint(expr=m.fs.z == m.fs.p1 + m.fs.p2)

    report = run_diagnostics(m, checks=["structural", "numerical", "scaling"])
    oob = [w for w in report.warnings if w.code == FIXED_OUT_OF_BOUNDS_CODE]
    assert [w.components for w in oob] == [["fs.p1"], ["fs.p2"]]
    codes = {w.code for w in report.warnings}
    assert {"numerical_failed", "scaling_failed"}.issubset(codes)
