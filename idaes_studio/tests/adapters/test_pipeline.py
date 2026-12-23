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
"""Staged initialization, scaling guard, real continuation and epsilon sweeps."""

from contextlib import nullcontext
from types import SimpleNamespace
import shutil

import pyomo.environ as pyo
import pytest

pytest.importorskip("fastapi")
from idaes.core.scaling import AutoScaler, get_scaling_factor, set_scaling_factor

from idaes_studio.adapters import pipeline
from idaes_studio.adapters.pipeline import (
    initialize_flowsheet,
    run_pareto_sweep,
    run_solve_pipeline,
)
from idaes_studio.kernel.solver_runtime import SolverRuntime
from idaes_studio.recovery.verify import boundary_closure


@pytest.fixture
def runtime(tmp_path):
    if not shutil.which("ipopt"):
        pytest.skip("Requires IPOPT")
    return SolverRuntime(tmp_path)


@pytest.mark.unit
def test_initializers():
    m = pyo.ConcreteModel()
    m.unit = pyo.Block()
    calls = []
    hooks = SimpleNamespace(custom_init=lambda model: calls.append(model.name))
    initialize_flowsheet(m, "hook", hooks=hooks)
    m.unit.default_initializer = lambda: SimpleNamespace(
        initialize=lambda unit: calls.append(unit.name)
    )
    initialize_flowsheet(m, "default", ["unit"])
    m.unit.default_initializer = None
    m.unit.initialize = lambda: calls.append("legacy")
    initialize_flowsheet(m, "unit_default", ["unit"])
    assert calls == [m.name, "unit", "legacy"]


@pytest.mark.unit
def test_precheck(tmp_path):
    m = pyo.ConcreteModel()
    m.x = pyo.Var()
    m.y = pyo.Var()
    m.c = pyo.Constraint(expr=m.x**2 == m.y)
    run = run_solve_pipeline(m, SolverRuntime(tmp_path))
    assert run.status == "failed" and run.stages == ["precheck"]
    assert "1 degrees of freedom" in run.error.message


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


def _record_scale(m):
    stages = []
    pipeline._scale(m, None, SimpleNamespace(stage=stages.append))
    return stages


def _mixed_model():
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=2)
    m.y = pyo.Var(initialize=3)
    m.limit = pyo.Constraint(expr=100 * m.x <= 300)
    m.off = pyo.Constraint(expr=m.x >= -1)
    m.off.deactivate()
    m.a = pyo.Constraint(expr=3e3 * m.x + 4e3 * m.y == 1.8e4)
    m.preset = pyo.Constraint(expr=5 * m.y == 15)
    set_scaling_factor(m.preset, 7)
    m.b = pyo.Constraint(expr=0.02 * m.y == 0.06)
    return m


@pytest.mark.component
def test_capability_matches_build():
    pipeline._probe_mixed_jacobian.cache_clear()
    assert pipeline.supports_mixed_jacobian_scaling() is _native_mixed_scaling()


@pytest.mark.component
def test_capability_cache_and_failures(monkeypatch):
    supported = pipeline.supports_mixed_jacobian_scaling()
    pipeline._probe_mixed_jacobian.cache_clear()
    with monkeypatch.context() as patch:
        patch.setattr(pipeline.AmplInterface, "available", lambda *a, **k: False)
        assert not pipeline.supports_mixed_jacobian_scaling()
        assert pipeline._probe_mixed_jacobian.cache_info().currsize == 0
    assert pipeline.supports_mixed_jacobian_scaling() is supported

    calls = []

    def broken(self, blk, **kwargs):
        calls.append(blk)
        raise RuntimeError("no Jacobian")

    def equalities_only(self, blk, **kwargs):
        # Correct equation factors alone do not establish mixed support.
        for name, factor in (("small", 20), ("large", 2e-4)):
            set_scaling_factor(blk.component(name), factor)

    with monkeypatch.context() as patch:
        patch.setattr(AutoScaler, "scale_constraints_by_jacobian_norm", broken)
        assert not pipeline.supports_mixed_jacobian_scaling()
        assert not pipeline.supports_mixed_jacobian_scaling()
        assert len(calls) == 1
        patch.setattr(AutoScaler, "scale_constraints_by_jacobian_norm", equalities_only)
        assert not pipeline.supports_mixed_jacobian_scaling()
    assert pipeline.supports_mixed_jacobian_scaling() is supported


@pytest.mark.component
def test_mixed_scaling_order():
    m = _mixed_model()
    stages = _record_scale(m)
    factors = [get_scaling_factor(c) for c in (m.limit, m.a, m.b)]
    if _native_mixed_scaling():
        assert stages == ["scaling"]
        # Row norms include the 1/|value| variable factors.
        assert factors == pytest.approx([1 / 200, 1 / (6e3 * 5**0.5), 1 / 0.06])
    else:
        assert stages == ["scaling", "skip_jacobian_inequalities"]
        assert factors == [None, None, None]
    assert get_scaling_factor(m.preset) == 7
    assert get_scaling_factor(m.off) is None and not m.off.active
    assert all(c.active for c in (m.limit, m.a, m.b, m.preset))


@pytest.mark.component
def test_equalities_always_scaled():
    m = _mixed_model()
    m.limit.deactivate()
    assert _record_scale(m) == ["scaling"]
    assert get_scaling_factor(m.a) == pytest.approx(1 / (6e3 * 5**0.5))
    assert get_scaling_factor(m.b) == pytest.approx(1 / 0.06)
    assert get_scaling_factor(m.preset) == 7
    assert not m.limit.active and get_scaling_factor(m.limit) is None


@pytest.mark.component
@pytest.mark.parametrize("engine, largest", [(False, 1e10), (True, 1e7)])
def test_factors_are_limited_only_for_the_engine(engine, largest, monkeypatch):
    monkeypatch.setattr(pipeline, "uses_engine", lambda m: engine)
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=1e-11)
    m.eq = pyo.Constraint(expr=1e-11 * m.x == 1e-22)
    _record_scale(m)
    # These are the limits of IDAES, except for the equations of ePC-SAFT models.
    assert get_scaling_factor(m.x) == pytest.approx(1e10)
    m.y = pyo.Var(initialize=1)
    m.small = pyo.Constraint(expr=1e-11 * m.y == 1e-11)
    _record_scale(m)
    assert get_scaling_factor(m.small) == pytest.approx(largest)


@pytest.mark.component
@pytest.mark.parametrize("missing", ["value", "library"])
def test_scaling_readiness(monkeypatch, missing):
    m = _mixed_model()
    if missing == "value":
        m.z = pyo.Var()
    else:
        monkeypatch.setattr(
            pipeline.AmplInterface, "available", lambda *a, **k: False
        )
    monkeypatch.setattr(
        AutoScaler,
        "scale_constraints_by_jacobian_norm",
        lambda *a, **k: pytest.fail("Jacobian scaling ran without its inputs"),
    )
    assert _record_scale(m) == ["scaling"]
    assert all(get_scaling_factor(c) is None for c in (m.limit, m.a, m.b))
    assert m.limit.active and get_scaling_factor(m.preset) == 7


@pytest.mark.component
def test_mixed_optimization_and_duals(runtime):
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=3)
    m.y = pyo.Var(initialize=0.5)
    m.limit = pyo.Constraint(expr=100 * m.y <= 50)
    m.eq = pyo.Constraint(expr=1e3 * m.x == 2e3)
    m.obj = pyo.Objective(expr=m.x**2 + (m.y - 1) ** 2)
    run = run_solve_pipeline(m, runtime, mode="optimize")
    assert run.status == "converged", run
    factors = [get_scaling_factor(c) for c in (m.limit, m.eq)]
    if _native_mixed_scaling():
        assert "skip_jacobian_inequalities" not in run.stages
        assert factors == pytest.approx([1 / 50, 1 / 3e3])
    else:
        assert "skip_jacobian_inequalities" in run.stages
        assert factors == [None, None]
    assert m.limit.active and m.eq.active
    assert [m.x.value, m.y.value] == pytest.approx([2, 0.5], abs=1e-6)
    assert pyo.value(m.obj) == pytest.approx(4.25, abs=1e-6)
    # Active limit: 2 (y - 1) = 100 * dual; equation: 2 x = 1000 * dual.
    assert m.dual[m.eq] == pytest.approx(4e-3, rel=1e-5)
    assert m.dual[m.limit] == pytest.approx(-0.01, rel=1e-5)
    metrics = runtime.store.load_metrics(run.job_id)
    assert metrics["inf_pr"] < 1e-7 and metrics["inf_du"] < 1e-7


@pytest.mark.integration
def test_continuation(runtime):
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=2)
    m.feed = pyo.Var(initialize=4)
    m.feed.fix()
    m.eq = pyo.Constraint(expr=m.x**2 == m.feed)
    direct = m.clone()
    direct.feed.fix(11)
    assert run_solve_pipeline(direct, runtime, pipeline="direct").status == "converged"
    events = []
    runtime.on_progress = events.append
    run = run_solve_pipeline(
        m,
        runtime,
        options={"max_iter": 0},
        homotopy={"variables": ["feed"], "targets": [11], "step_init": 0.5},
    )
    assert run.status == "converged" and run.termination_condition == "optimal", run
    assert "primary_failed_iterationLimit" in run.stages
    assert any(e.stage == "homotopy" and e.iterations for e in events)
    assert m.feed.value == 11
    relative = abs(m.x.value / direct.x.value - 1)
    print(f"direct={direct.x.value} homotopy={m.x.value} relative={relative:.4g}")
    assert relative < 1e-6


@pytest.mark.integration
def test_pareto_keeps_infeasible_point(runtime):
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=0.5, bounds=(0, 2))
    m.limit = pyo.Param(initialize=0.5, mutable=True)
    m.minimum = pyo.Constraint(expr=m.x >= m.limit)
    m.cost = pyo.Objective(expr=m.x**2)
    starts = []
    runtime.on_progress = lambda event: (
        starts.append(m.x.value)
        if event.stage == "primary" and not event.iterations
        else None
    )
    run = run_pareto_sweep(
        m, runtime, parameter="limit", epsilons=[1, 3, 1.5], values=["x"]
    )
    assert [p.status for p in run.pareto] == [
        "converged",
        "infeasible",
        "converged",
    ], run
    first, failed, last = run.pareto
    assert failed.snapshot is None and failed.error
    assert (
        run.status == "infeasible" and run.termination_condition == "locallyInfeasible"
    )
    assert failed.error.details["inf_pr"] >= 0.99
    assert first.snapshot != last.snapshot
    assert first.objective == pytest.approx(1) and last.objective == pytest.approx(2.25)
    assert starts == pytest.approx([0.5, 1, 1])
    assert runtime.store.load_run(run.job_id) == run
    runtime.store.restore(m, first.snapshot)
    assert m.x.value == pytest.approx(1) and pyo.value(m.limit) == 1


@pytest.mark.component
def test_sequential_and_block_triangular():
    from pyomo.network import Arc, Port

    m = pyo.ConcreteModel()
    m.a = pyo.Block()
    m.b = pyo.Block()
    seen = []
    for unit in [m.a, m.b]:
        unit.x = pyo.Var(initialize=1)
        unit.port = Port()
        unit.port.add(unit.x, "x")
        unit.initialize = lambda u=unit: seen.append(u.name)
    m.arc = Arc(source=m.a.port, destination=m.b.port)
    pyo.TransformationFactory("network.expand_arcs").apply_to(m)
    initialize_flowsheet(m, "sequential")
    assert seen == ["a", "b"]
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=2)
    m.c = pyo.Constraint(expr=m.x**2 == 9)
    initialize_flowsheet(m, "block_triangular")
    assert m.x.value == pytest.approx(3)


def _network(recycle=False):
    """Ideal benzene and toluene through two heaters, with one unit on its own."""
    from idaes.core import FlowsheetBlock
    from idaes.models.properties.modular_properties.base.generic_property import (
        GenericParameterBlock,
    )
    from idaes.models.unit_models import Heater
    from idaes_studio.databank.expand import materialize_config
    from pyomo.network import Arc

    m = pyo.ConcreteModel()
    m.fs = FlowsheetBlock(dynamic=False)
    m.fs.thermo = GenericParameterBlock(
        **materialize_config(
            dict(method="ideal", components=["benzene", "toluene"], phases="V")
        )
    )
    # The downstream unit comes first.
    for name in ("second", "first", "alone"):
        m.fs.add_component(name, Heater(property_package=m.fs.thermo))
    m.fs.arc = Arc(source=m.fs.first.outlet, destination=m.fs.second.inlet)
    if recycle:
        m.fs.back = Arc(source=m.fs.second.outlet, destination=m.fs.first.inlet)
    pyo.TransformationFactory("network.expand_arcs").apply_to(m)
    for unit, T in ((m.fs.first, 400), (m.fs.alone, 420)):
        unit.inlet.flow_mol.fix(7)
        unit.inlet.pressure.fix(1e5)
        unit.inlet.temperature.fix(T)
        unit.inlet.mole_frac_comp[0, "benzene"].fix(0.3)
        unit.inlet.mole_frac_comp[0, "toluene"].fix(0.7)
        unit.outlet.temperature.fix(T + 50)
    m.fs.second.heat_duty.fix(1000)
    return m


@pytest.mark.component
@pytest.mark.solver
def test_auto_initializes_in_flow_order(runtime):
    m = _network()
    strategy = initialize_flowsheet(m)
    inlet = m.fs.second.inlet
    assert inlet.temperature[0].value == pytest.approx(450)
    assert inlet.flow_mol[0].value == pytest.approx(7)
    assert inlet.mole_frac_comp[0, "benzene"].value == pytest.approx(0.3)
    # A unit without connections is initialized too.
    assert m.fs.alone.heat_duty[0].value > 1000
    assert strategy == ["sequential"] and not inlet.temperature[0].fixed
    # Recycles, targets and hooks keep the previous behavior.
    assert initialize_flowsheet(_network(recycle=True)) == ["unit_default"]
    assert initialize_flowsheet(_network(), targets=["alone"]) == ["unit_default"]
    calls = []
    hooks = SimpleNamespace(custom_init=calls.append)
    assert initialize_flowsheet(m, hooks=hooks) == ["hook"] and calls == [m]


@pytest.mark.component
def test_failed_flow_order_releases_inlets():
    m = _network()
    m.fs.first.default_initializer = m.fs.second.default_initializer = None
    m.fs.first.initialize = lambda: None

    def fail():
        raise RuntimeError("no solution")

    m.fs.second.initialize = fail
    fixed = {v.name for v in m.component_data_objects(pyo.Var) if v.fixed}
    with pytest.raises(RuntimeError, match="no solution"):
        initialize_flowsheet(m)
    assert fixed == {v.name for v in m.component_data_objects(pyo.Var) if v.fixed}


@pytest.mark.component
@pytest.mark.solver
def test_auto_solves_connected_flash(connected_flash, runtime):
    """The property scalers raise ValueError without default factors for the flows."""
    m = connected_flash
    fs = m.fs
    run = run_solve_pipeline(m, runtime)
    assert run.status == "converged", run
    assert "skip_scaler_FLASH" in run.stages
    out = fs.FLASH.control_volume.properties_out[0]
    assert 0.1 < pyo.value(out.phase_frac["Vap"]) < 0.9
    feeds = [fs.FEED_1.properties[0], fs.FEED_2.properties[0]]
    mass, energy = boundary_closure(feeds, [out], [fs.HEATER.heat_duty[0]])
    assert mass < 1e-9 and energy < 1e-8
    # A skipped unit scaler does not change how inequalities are handled.
    for suffix in m.component_objects(pyo.Suffix):
        suffix.clear()
    fs.limit = pyo.Constraint(expr=1e-3 * fs.HEATER.heat_duty[0] <= 1e3)
    stages = _record_scale(m)
    balance = fs.HEATER.control_volume.enthalpy_balances[0]
    assert "skip_scaler_FLASH" in stages and fs.limit.active
    if _native_mixed_scaling():
        assert "skip_jacobian_inequalities" not in stages
        # One row entry, 1e-3 times the duty that scales the variable.
        assert get_scaling_factor(fs.limit) == pytest.approx(
            1e3 / fs.HEATER.heat_duty[0].value
        )
        assert get_scaling_factor(balance) is not None
    else:
        assert stages[-1] == "skip_jacobian_inequalities"
        assert get_scaling_factor(fs.limit) is get_scaling_factor(balance) is None


@pytest.mark.component
@pytest.mark.solver
def test_peng_robinson_factors_are_not_adjusted(connected_flash, runtime, monkeypatch):
    """The rows have the names that adjusted_factors changes for ePC-SAFT."""
    m = connected_flash
    assert run_solve_pipeline(m, runtime).status == "converged"

    def factors():
        for suffix in m.component_objects(pyo.Suffix):
            suffix.clear()
        _record_scale(m)
        parts = m.component_data_objects((pyo.Var, pyo.Constraint))
        return {c.name: get_scaling_factor(c) for c in parts}

    scaled = factors()
    balance = "fs.HEATER.control_volume.enthalpy_balances[0.0]"
    assert scaled[balance] and any("_teq_constraint" in name for name in scaled)
    monkeypatch.setattr(pipeline, "adjusted_factors", lambda m: nullcontext())
    assert scaled == factors()
