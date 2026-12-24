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
from types import SimpleNamespace

import pyomo.environ as pyo
import pytest
from idaes.core import FlowsheetBlock
from idaes.core.scaling import AutoScaler, get_scaling_factor, set_scaling_factor
from idaes.models.flowsheets.demo_flowsheet import build_flowsheet, set_dof
from idaes.models.properties.modular_properties.base.generic_property import (
    GenericParameterBlock,
)
from idaes.models.unit_models import Feed

from idaes_studio.adapters import pipeline
from idaes_studio.adapters.pipeline import run_solve_pipeline
from idaes_studio.examples.hda_membrane.custom import gas
from idaes_studio.kernel.checkpoint import capture_checkpoint, restore_checkpoint
from idaes_studio.kernel.solver_runtime import SolverRuntime
from idaes_studio.kernel.specs import apply_specs
from idaes_studio.recovery import scaling
from idaes_studio.recovery.contracts import RecoveryReport
from idaes_studio.recovery.verify import boundary_closure, verify
from idaes_studio.workspace.schema import FlowsheetDocument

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
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=0.1)
    m.y = pyo.Var(initialize=0.2)
    m.total = pyo.Constraint(expr=m.x + m.y == 0.3)
    set_scaling_factor(m.total, 1e9)
    # In double precision, 0.1 + 0.2 is 0.3 + 5.6e-17.
    assert pyo.value(m.total.body) != 0.3
    assert 1e9 * abs(pyo.value(m.total.body) - 0.3) > 1e-8
    check = verify(m, 1e-8)
    assert check.passed, check
    # Twenty times that error is not rounding.
    m.y.set_value(0.2 + 1e-15)
    check = verify(m, 1e-8)
    assert not check.passed and check.worst_equation == "total"


def _sum_and_difference(size=10.0):
    m = pyo.ConcreteModel()
    m.fs = pyo.Block()
    m.fs.x = pyo.Var()
    m.fs.y = pyo.Var()
    m.fs.total = pyo.Constraint(pyo.Any)
    m.fs.difference = pyo.Constraint(pyo.Any)
    _resize(m, size)
    return m


def _resize(m, size):
    m.fs.x.set_value(size)
    m.fs.y.set_value(2 * size)
    m.fs.total[0] = m.fs.x + m.fs.y == 3 * size
    m.fs.difference[0] = m.fs.x - m.fs.y == -size


def _runs(tmp_path, hooks=None):
    if not shutil.which("ipopt"):
        pytest.skip("Requires IPOPT")
    runtime = SolverRuntime(tmp_path)

    def run(m, name, **recovery):
        options = {"studio_recovery": recovery} if recovery else None
        result = run_solve_pipeline(
            m, runtime, pipeline=name, options=options, hooks=hooks
        )
        assert result.status == "converged", result

    return run


def test_guided_replaces_factors_of_every_earlier_run(tmp_path):
    run, m = _runs(tmp_path), _sum_and_difference(10)
    run(m, "auto")
    assert get_scaling_factor(m.fs.x) == pytest.approx(1 / 10)
    for size in (1e3, 1e5, 10):
        _resize(m, size)
        run(m, "guided")
        assert get_scaling_factor(m.fs.x) == pytest.approx(1 / size)
        assert get_scaling_factor(m.fs.total[0]) == pytest.approx(1 / (5**0.5 * size))
    # A snapshot and a copy keep the record of whose factors they hold.
    saved = capture_checkpoint(m)
    _resize(m, 1e3)
    run(m, "guided")
    restore_checkpoint(m, saved)
    copy = m.clone()
    for model in (m, copy):
        _resize(model, 1e5)
        run(model, "guided")
        assert get_scaling_factor(model.fs.x) == pytest.approx(1e-5)


def test_specified_factor_stays(tmp_path):
    """Even with the value that Studio had chosen."""
    run, m = _runs(tmp_path), _sum_and_difference(10)
    run(m, "auto")

    factor = get_scaling_factor(m.fs.x)
    doc = FlowsheetDocument(specs=[dict(op="scale_spec", target="x", factor=factor)])
    apply_specs(m, doc)
    _resize(m, 30)
    run(m, "guided")
    assert get_scaling_factor(m.fs.x) == factor
    assert get_scaling_factor(m.fs.y) == pytest.approx(1 / 60)
    # Without the specification, Studio chooses the factor again.
    apply_specs(m, FlowsheetDocument())
    run(m, "guided")
    assert get_scaling_factor(m.fs.x) == pytest.approx(1 / 30)


def test_hook_factor_stays(tmp_path):
    hooks = SimpleNamespace(custom_scaling=lambda m: set_scaling_factor(m.fs.x, 7))
    run, m = _runs(tmp_path, hooks), _sum_and_difference(10)
    run(m, "auto")
    run(m, "guided", use_hooks=False)
    assert get_scaling_factor(m.fs.x) == 7
    assert get_scaling_factor(m.fs.y) == pytest.approx(1 / 20)


@pytest.mark.parametrize("engine", [False, True])
@pytest.mark.parametrize("size", [1e-8, 1e-9, 1e-11])
def test_tiny_variable_does_not_hide_an_error(engine, size, tmp_path, monkeypatch):
    """Without its own factor, a small x gives a small row, which hides an error."""
    runs = ["auto"]
    if engine:
        # The limits for ePC-SAFT models, in every pipeline that applies them.
        monkeypatch.setattr(pipeline, "uses_engine", lambda m: True)
        monkeypatch.setattr(scaling, "uses_engine", lambda m: True)
        runs.append("guided")
    for name in runs:
        m = pyo.ConcreteModel()
        m.x = pyo.Var(initialize=size, bounds=(0, 1))
        m.y = pyo.Var(initialize=1 / size, bounds=(0, 1e16))
        m.sum = pyo.Constraint(expr=m.x / size + size * m.y == 3)
        m.product = pyo.Constraint(expr=m.x * m.y == 2)
        _runs(tmp_path)(m, name)
        assert pyo.value(m.x * m.y) == pytest.approx(2, rel=1e-8)
        assert pyo.value(m.x / size + size * m.y) == pytest.approx(3, rel=1e-8)


@pytest.mark.solver
def test_guided_after_auto(connected_flash, tmp_path):
    """Peng–Robinson: the vapor disappears between the two Guided runs."""
    run, m = _runs(tmp_path), connected_flash
    duty = m.fs.HEATER.heat_duty[0]
    set_scaling_factor(duty, 7e-5)
    run(m, "auto")
    first = duty.value
    run(m, "guided")
    assert duty.value == pytest.approx(first, rel=1e-8)
    for feed in (m.fs.FEED_1, m.fs.FEED_2):
        feed.pressure[0].fix(3e5)
    run(m, "guided")
    out = m.fs.FLASH.control_volume.properties_out[0]
    assert out.phase_frac["Vap"].value < 1e-6
    feeds = [m.fs.FEED_1.properties[0], m.fs.FEED_2.properties[0]]
    mass, energy = boundary_closure(feeds, [out], [duty])
    assert mass < 1e-9 and energy < 1e-8
    # The factor set before every run stays.
    assert get_scaling_factor(duty) == 7e-5
