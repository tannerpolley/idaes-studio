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
"""Physical and numerical guardrails on the guided scaling stage."""

import shutil

import pyomo.environ as pyo
import pytest
from idaes.core import FlowsheetBlock
from idaes.core.scaling import AutoScaler, get_scaling_factor, set_scaling_factor
from idaes.core.util.math import smooth_min
from idaes.models.flowsheets.demo_flowsheet import build_flowsheet, set_dof
from idaes.models.properties.modular_properties.base.generic_property import (
    GenericParameterBlock,
)
from idaes.models.unit_models import Feed

from idaes_studio.adapters.pipeline import run_solve_pipeline
from idaes_studio.examples.hda_membrane.custom import gas
from idaes_studio.kernel.solver_runtime import SolverRuntime
from idaes_studio.recovery import scaling
from idaes_studio.recovery.contracts import RecoveryReport
from idaes_studio.recovery.verify import verify

pytestmark = pytest.mark.component


def test_vapor_only_precheck(monkeypatch):
    m = pyo.ConcreteModel()
    m.fs = FlowsheetBlock(dynamic=False)
    m.fs.gas = GenericParameterBlock(**gas)
    m.fs.feed = Feed(property_package=m.fs.gas)

    def forbidden(*args, **kwargs):
        pytest.fail("A vapor-only component reached the unit scaler")

    monkeypatch.setattr(m.fs.feed.default_scaler, "scale_model", forbidden)
    result = scaling.apply_guarded_scaling(m, None)
    assert result.units_skipped[0].reason_code == "vapor_only_phase_equilibrium"
    assert [
        (h.unit_id, h.count)
        for h in result.hazards
        if h.code == "vapor_only_phase_equilibrium"
    ] == [("feed", 2)]


def test_non_modular_btx_vle_runs_unit_scalers():
    m = build_flowsheet()
    set_dof(m)
    result = scaling.apply_guarded_scaling(m, None)
    assert not any(h.code == "vapor_only_phase_equilibrium" for h in result.hazards)
    assert not any(
        item.reason_code == "vapor_only_phase_equilibrium"
        for item in result.units_skipped
    )
    assert {"M01", "H02", "F03"} <= set(result.units_scaled)


def _native_mixed_scaling():
    """Classify the build independently of the production probe."""
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=1)
    m.limit = pyo.Constraint(expr=1e4 * m.x <= 1e5)
    m.eq = pyo.Constraint(expr=1e-2 * m.x == 1e-2)
    AutoScaler().scale_constraints_by_jacobian_norm(m)
    return get_scaling_factor(m.limit) == pytest.approx(1e-4) and get_scaling_factor(
        m.eq
    ) == pytest.approx(100)


@pytest.mark.parametrize("fallback", [False, True])
def test_inequality_first(monkeypatch, fallback):
    native = _native_mixed_scaling() and not fallback
    if fallback:
        # Exercise the safe path on fixed builds too.
        monkeypatch.setattr(scaling, "supports_mixed_jacobian_scaling", lambda: False)
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=2)
    m.y = pyo.Var(initialize=3)
    m.limit = pyo.Constraint(expr=100 * m.x + 100 * m.y <= 900)
    m.off = pyo.Constraint(expr=m.x >= -1)
    m.off.deactivate()
    m.kept = pyo.Constraint(expr=m.y <= 50)
    set_scaling_factor(m.kept, 5)
    m.a = pyo.Constraint(expr=3e3 * m.x + 4e3 * m.y == 1.8e4)
    m.preset = pyo.Constraint(expr=5 * m.y == 15)
    set_scaling_factor(m.preset, 7)
    m.b = pyo.Constraint(expr=0.02 * m.y == 0.06)
    calls = []
    original = AutoScaler.scale_constraints_by_jacobian_norm

    def record(self, block, *args, **kwargs):
        if block is m:
            calls.append((m.limit.active, m.kept.active, m.a.active))
        return original(self, block, *args, **kwargs)

    monkeypatch.setattr(AutoScaler, "scale_constraints_by_jacobian_norm", record)
    info = scaling.ScalingTelemetry(mechanism="auto_only")
    scaling._scale_target(m, info)
    # Native scaling sees the real model; the fallback sees equations only.
    assert calls == [(native, native, True)]
    assert [(h.code, h.count) for h in info.hazards] == (
        [] if native else [("mixed_inequality_jacobian", 2)]
    )
    assert get_scaling_factor(m.limit) == pytest.approx(
        1 / (200**2 + 300**2) ** 0.5 if native else 1 / 900
    )
    assert get_scaling_factor(m.a) == pytest.approx(1 / (6e3**2 + 12e3**2) ** 0.5)
    assert get_scaling_factor(m.b) == pytest.approx(1 / 0.06)
    assert get_scaling_factor(m.kept) == 5 and get_scaling_factor(m.preset) == 7
    assert get_scaling_factor(m.off) is None and not m.off.active
    assert all(c.active for c in (m.limit, m.kept, m.a, m.preset, m.b))


@pytest.mark.parametrize("missing", ["value", "library"])
def test_mixed_readiness(monkeypatch, missing):
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=None if missing == "value" else 2)
    m.limit = pyo.Constraint(expr=100 * m.x <= 300)
    m.eq = pyo.Constraint(expr=m.x == 2)
    if missing == "library":
        monkeypatch.setattr(scaling.AmplInterface, "available", lambda *a, **k: False)
    result = scaling.apply_guarded_scaling(m, None)
    codes = [h.code for h in result.hazards]
    assert "jacobian_unavailable" in codes
    assert "mixed_inequality_jacobian" not in codes
    assert m.limit.active and m.eq.active
    assert get_scaling_factor(m.limit) is None and get_scaling_factor(m.eq) is None


def test_guided_mixed_optimization(tmp_path):
    if not shutil.which("ipopt"):
        pytest.skip("Requires IPOPT")
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=3)
    m.y = pyo.Var(initialize=0.5)
    m.limit = pyo.Constraint(expr=100 * m.y <= 50)
    m.eq = pyo.Constraint(expr=1e3 * m.x == 2e3)
    m.obj = pyo.Objective(expr=m.x**2 + (m.y - 1) ** 2)
    runtime = SolverRuntime(tmp_path)
    run = run_solve_pipeline(m, runtime, mode="optimize", pipeline="guided")
    assert run.status == "converged", run
    report = RecoveryReport.model_validate_json(
        (runtime.job_dir / "recovery/report.json").read_bytes()
    )
    telemetry = next(s.scaling for s in report.stages if s.scaling)
    assert not telemetry.reverted
    assert any(h.code == "mixed_inequality_jacobian" for h in telemetry.hazards) is (
        not _native_mixed_scaling()
    )
    # One-variable rows: both methods give 1/50 here, and 1/3000 for the equation.
    assert get_scaling_factor(m.limit) == pytest.approx(1 / 50)
    assert get_scaling_factor(m.eq) == pytest.approx(1 / 3e3)
    assert [m.x.value, m.y.value] == pytest.approx([2, 0.5], abs=1e-6)
    assert pyo.value(m.obj) == pytest.approx(4.25, abs=1e-6)
    assert m.dual[m.eq] == pytest.approx(4e-3, rel=1e-5)
    assert m.dual[m.limit] == pytest.approx(-0.01, rel=1e-5)
    metrics = runtime.store.load_metrics(run.job_id)
    assert metrics["inf_pr"] < 1e-7 and metrics["inf_du"] < 1e-7


def test_missing_tiny_and_existing():
    m = pyo.ConcreteModel()
    m.x = pyo.Var(
        [1, 2, 3, 4], initialize={1: 0, 2: 1e-14, 3: None, 4: 0}, bounds=(-3, 4)
    )
    set_scaling_factor(m.x[4], 7)
    m.eq = pyo.Constraint(expr=m.x[1] == 0)
    result = scaling.apply_guarded_scaling(m, None)
    assert result.mechanism == "legacy_present"
    assert [get_scaling_factor(v) for v in m.x.values()] == [0.25, 0.25, 0.25, 7]
    assert {h.code: h.count for h in result.hazards} == {
        "tiny_reference_value": 3,
        "jacobian_unavailable": 1,
    }
    assert get_scaling_factor(m.eq) is None


@pytest.mark.parametrize("condition", [101, float("inf")])
def test_revert(monkeypatch, condition):
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=2)
    m.eq = pyo.Constraint(expr=m.x == 3)
    set_scaling_factor(m.x, 7)
    measurements = iter([10, condition])
    monkeypatch.setattr(scaling, "jacobian_cond", lambda *a, **kw: next(measurements))
    result = scaling.apply_guarded_scaling(m, None)
    assert result.reverted and result.hazards[-1].code == "condition_worsened"
    assert get_scaling_factor(m.x) == 7 and get_scaling_factor(m.eq) is None


def test_relative_gate_and_bounds():
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=1e7 + 1e-4)
    m.eq = pyo.Constraint(expr=m.x == 1e7)
    set_scaling_factor(m.eq, 1e-7)
    check = verify(m, 1e-8)
    assert check.passed and check.max_unscaled_residual > 1e-8
    m.x.setub(1e7)
    assert not verify(m, 1e-8).passed
    m.x.setub(None)
    m.y = pyo.Var(initialize=0.01)
    m.small = pyo.Constraint(expr=m.y <= 0)
    set_scaling_factor(m.small, 1e-8)
    check = verify(m, 1e-8)
    assert not check.passed and check.max_scaled_residual < 1e-8


def test_hook_preserves_existing_and_unit_filter():
    from types import SimpleNamespace

    m = pyo.ConcreteModel()
    m.a = pyo.Block()
    m.b = pyo.Block()
    for block in (m.a, m.b):
        block.x = pyo.Var(initialize=4)
        block.c = pyo.Constraint(expr=block.x == 5)
    set_scaling_factor(m.a.x, 7)

    def hook(model):
        set_scaling_factor(model.a.x, 3, overwrite=True)
        set_scaling_factor(model.b.x, 11)

    hooks = SimpleNamespace(custom_scaling=hook)
    scaling.apply_guarded_scaling(m, None, hooks=hooks, units=["a"])
    assert get_scaling_factor(m.a.c) is not None
    assert get_scaling_factor(m.b.x) is None and get_scaling_factor(m.b.c) is None
    scaling.apply_guarded_scaling(m, None, hooks=hooks)
    assert get_scaling_factor(m.a.x) == 7 and get_scaling_factor(m.b.x) == 11


def test_rounding_error_is_not_a_residual():
    """A subcooled liquid leaves about 5e-11 mol/s of vapor in its smoothed split."""
    m = pyo.ConcreteModel()
    m.s = pyo.Var(initialize=51.6071)
    m.vapor = pyo.Var(initialize=1e-8 / (4 * 51.6071))
    m.split = pyo.Constraint(expr=smooth_min(m.s, m.vapor, 1e-4) == 0)
    set_scaling_factor(m.split, 9e9)
    check = verify(m, 1e-8)
    assert check.passed, check
    # An error of one percent in the vapor flow is well above rounding.
    m.vapor.set_value(m.vapor.value * 1.01)
    check = verify(m, 1e-8)
    assert not check.passed and check.worst_equation == "split"


@pytest.mark.solver
def test_guided_after_auto(connected_flash, tmp_path):
    if not shutil.which("ipopt"):
        pytest.skip("Requires IPOPT")
    m, runtime = connected_flash, SolverRuntime(tmp_path)
    duty = m.fs.HEATER.heat_duty[0]
    set_scaling_factor(duty, 7e-5)
    runs = []
    for pipeline in ("auto", "guided"):
        run = run_solve_pipeline(m, runtime, pipeline=pipeline)
        assert run.status == "converged", run
        runs.append(duty.value)
    assert runs[1] == pytest.approx(runs[0], rel=1e-8)
    # The factor set before both runs stays.
    assert get_scaling_factor(duty) == 7e-5
