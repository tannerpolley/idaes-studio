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
"""Real process boundaries, timing and result loading."""

import os
import shutil
import signal
import time
from threading import Event
from types import SimpleNamespace

import pyomo.environ as pyo
import pytest
from pyomo.contrib.solver.common.results import SolutionStatus, TerminationCondition
from pyomo.contrib.solver.solvers.ipopt import Ipopt

pytest.importorskip("fastapi")
from idaes_studio.databank.epcsaft_store import PropertyError
from idaes_studio.kernel import solver_runtime
from idaes_studio.kernel.ipopt import ManagedIpopt, parse_iteration
from idaes_studio.kernel.solver_runtime import SolverRuntime


@pytest.fixture
def ipopt():
    path = shutil.which("ipopt")
    if not path or not shutil.which("stdbuf"):
        pytest.skip("Requires IPOPT and stdbuf")
    return path


@pytest.mark.unit
def test_parse_restoration():
    row = parse_iteration("  34r-1.0e+06 1e-3 2.0 -2.0 0.1 - 1.00 0.25h 3")
    assert row.model_dump() == dict(
        iter=34,
        obj=-1e6,
        inf_pr=0.001,
        inf_du=2,
        lg_mu=-2,
        d_norm=0.1,
        lg_rg=None,
        alpha_du=1,
        alpha_pr=0.25,
        ls=3,
        restoration=True,
    )
    assert parse_iteration("Number of Iterations....: 34") is None


@pytest.mark.integration
@pytest.mark.parametrize("legacy", [False, True])
def test_live_short_log(legacy, ipopt, tmp_path):
    # Independent Rosenbrock pairs keep the iteration table below a single
    # 4 KB pipe buffer despite a multi-second solve.
    m = pyo.ConcreteModel()
    n = 40000
    m.x = pyo.Var(range(n), initialize=-1.2)
    m.y = pyo.Var(range(n), initialize=1)
    m.obj = pyo.Objective(
        expr=sum(
            100 * (m.y[i] - m.x[i] ** 2) ** 2 + (1 - m.x[i]) ** 2 for i in range(n)
        )
    )
    events = []
    start = time.monotonic()

    def observe(rows):
        events.append((time.monotonic(), rows))

    if legacy:

        def operation(rt):
            rt.stage("legacy")
            with rt.legacy_ipopt():
                result = pyo.SolverFactory("ipopt").solve(m)
            return "converged" if pyo.check_optimal_termination(result) else "failed"

        runtime = SolverRuntime(tmp_path, on_iterations=observe, executable=ipopt)
        run = runtime.solve(m, operation=operation)
        assert run.status == "converged", run
        log = (runtime.job_dir / "ipopt.log").read_text()
    else:
        solver = ManagedIpopt(executable=ipopt, on_iterations=observe)
        result = solver.solve(m)
        assert (
            result.termination_condition
            == TerminationCondition.convergenceCriteriaSatisfied
        )
        log = result.solver_log
    end = time.monotonic()
    count = int(
        next(
            line.split()[-1]
            for line in log.splitlines()
            if line.startswith("Number of Iterations")
        )
    )
    assert events[0][1][0].iter == 0
    assert [r.iter for _, batch in events for r in batch] == list(range(count + 1))
    assert all(b[0] - a[0] >= 0.099 for a, b in zip(events, events[1:-1]))
    print(
        f"stream legacy={legacy} total={end-start:.4f}s lead={end-events[0][0]:.4f}s span={events[-1][0]-events[0][0]:.4f}s batches={len(events)} final={events[-1][1][-1].iter}"
    )
    assert end - events[0][0] >= 0.5
    assert events[-1][0] - events[0][0] >= 0.5


@pytest.mark.integration
@pytest.mark.parametrize("legacy", [False, True])
def test_live_cancel(legacy, ipopt, tmp_path):
    m = pyo.ConcreteModel()
    n = 1500
    m.x = pyo.Var(range(n), initialize=-1.2)
    m.obj = pyo.Objective(
        expr=sum(
            100 * (m.x[i + 1] - m.x[i] ** 2) ** 2 + (1 - m.x[i]) ** 2
            for i in range(n - 1)
        )
    )
    before = m.x.extract_values()
    requests = []

    def interrupt(rows):
        if not requests:
            requests.append((time.monotonic(), rt.active_pgid, rows[0].iter))
            rt.cancel_active_job()

    def operation(runtime):
        m.x[0].set_value(0.25)
        if legacy:
            runtime.stage("legacy")
            with runtime.legacy_ipopt():
                solver = pyo.SolverFactory("ipopt")
                assert solver.executable() == str(tmp_path / ".idaes-studio/bin/ipopt")
                solver.solve(m)
            return "converged"
        return runtime.primary(m)

    rt = SolverRuntime(tmp_path, on_iterations=interrupt, executable=ipopt)
    run = rt.solve(m, operation=operation)
    assert requests, run
    sent, pgid, iteration = requests[0]
    latency = time.monotonic() - sent
    assert pgid and pgid != os.getpgrp() and iteration == 0
    with pytest.raises(ProcessLookupError):
        os.killpg(pgid, 0)
    assert run.status == "cancelled" and not run.iterate_recovered
    assert rt.active_pgid is None and not rt.cancel_active_job()
    assert m.x.extract_values() == before
    assert rt.store.load_run(run.job_id) == run
    print(f"legacy={legacy} cancel={latency:.4f}s pgid={pgid} gone restored={n}")
    assert latency <= 3


@pytest.mark.integration
def test_sigkill_escalation(tmp_path):
    # An executable with no further stdout and SIGINT ignored exercises both
    # the silent-pipe path and the escalation timer.
    exe = tmp_path / "stubborn"
    exe.write_text("#!/bin/sh\ntrap '' INT\necho ready\nexec sleep 30\n")
    exe.chmod(0o700)
    from idaes_studio.kernel.ipopt import _run_process

    ids, lines = [], []
    start = time.monotonic()
    code, reason = _run_process(
        [str(exe)], os.environ, lines.append, lambda: bool(lines), ids.append
    )
    assert 3 <= time.monotonic() - start < 5
    assert code == -signal.SIGKILL and reason == "cancelled"
    with pytest.raises(ProcessLookupError):
        os.killpg(ids[0], 0)


@pytest.mark.component
def test_presolve_duals(ipopt):
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=3)
    m.c = pyo.Constraint(expr=m.x == 2)
    m.obj = pyo.Objective(expr=m.x**2)
    baseline = m.clone()
    baseline.dual = pyo.Suffix(direction=pyo.Suffix.IMPORT)
    Ipopt(executable=ipopt).solve(baseline)
    assert baseline.dual.get(baseline.c) is None
    result = ManagedIpopt(executable=ipopt, require_duals=True).solve(
        m, writer_config={"linear_presolve": True}
    )
    assert not result.solver_config.writer_config.linear_presolve
    print(f"dual={m.dual[m.c]}")
    assert m.dual[m.c] == pytest.approx(4)


@pytest.mark.integration
def test_event_interrupt_no_solution(ipopt, tmp_path):
    m = pyo.ConcreteModel()
    m.x = pyo.Var(range(600), initialize=-1.2)
    m.obj = pyo.Objective(
        expr=sum(
            100 * (m.x[i + 1] - m.x[i] ** 2) ** 2 + (1 - m.x[i]) ** 2
            for i in range(599)
        )
    )
    stop = Event()
    result = ManagedIpopt(
        executable=ipopt, cancel_event=stop, on_iterations=lambda rows: stop.set()
    ).solve(m, working_dir=str(tmp_path))
    assert result.termination_condition == TerminationCondition.interrupted
    assert (
        result.extra_info.status == "cancelled"
        and not result.extra_info.iterate_recovered
    )
    assert result.extra_info.return_code == -signal.SIGINT
    assert not list(tmp_path.glob("*.sol"))
    print(f"event return_code={result.extra_info.return_code} no .sol")


@pytest.mark.unit
def test_scoped_cancel_and_rollback(tmp_path):
    rt = SolverRuntime(tmp_path)
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=1)

    def operation(runtime):
        m.x.fix(2)
        assert not runtime.cancel_active_job("another")
        with pytest.raises(RuntimeError, match="already running"):
            runtime.solve(m)
        assert runtime.cancel_active_job("target")
        runtime.stage("late")
        return "converged"

    run = rt.solve(m, operation=operation, job_id="target")
    assert run.status == "cancelled" and run.stages == []
    assert m.x.value == 1 and not m.x.fixed


@pytest.mark.component
@pytest.mark.parametrize("keep", [False, True])
def test_stop_without_a_solution_reports_why(keep, ipopt, tmp_path):
    """Ipopt writes no solution when a derivative does not exist at the start."""
    m = pyo.ConcreteModel()
    m.x, m.y = pyo.Var(initialize=0), pyo.Var(initialize=1)
    m.root = pyo.Constraint(expr=pyo.sqrt(m.x) + m.y**2 == 2)
    m.product = pyo.Constraint(expr=m.x * m.y == 1)
    runtime = SolverRuntime(tmp_path, executable=ipopt)
    run = runtime.solve(m, operation=lambda rt: rt.primary(m, load_failed_iterate=keep))
    assert (run.status, run.termination_condition) == ("failed", "error")
    assert run.error.message == (
        "Ipopt returned no solution. "
        "Error evaluating constraint 1: can't evaluate sqrt'(0)."
    )
    assert (m.x.value, m.y.value, run.iterate_recovered) == (0, 1, False)
    # The runtime stays usable, and a later solve does not repeat the message.
    m.x.set_value(4)
    run = runtime.solve(m, options=dict(max_iter=0))
    assert (run.status, run.error) == ("failed", None)
    assert runtime.solve(m).status == "converged"


_IPOPT_BANNER = "This program contains Ipopt, a library for large-scale nonlinear optimization.\n"
_EQ_ABSENT_LINE = (
    "epcsaft_equilibrium failure: "
    "epcsaft_equilibrium:phase_boundary_not_differentiable:phase[0].amount[4]: "
    "solid {solid} is absent at the solved state "
    "controls=[343.15, 100000.0, 55.5, 0.1, 3.0, 1.15]\n"
)
_INVALID_NUMBER_EXIT = (
    'Error in an AMPL evaluation. Run with "halt_on_ampl_error yes" to see details.\n'
    "Number of Iterations....: 0\n"
    "EXIT: Invalid number in NLP function or derivative detected.\n"
)


def _stub_ipopt(monkeypatch, outcomes):
    """Replace ManagedIpopt with scripted logs and Pyomo results."""
    queue = iter(outcomes)

    class _FakeIpopt:
        def __init__(self, **kwargs):
            pass

        def solve(self, m, *, tee=(), **kwargs):
            log_text, status, condition, iters, solver_message = next(queue)
            for target in tee:
                target.write(log_text)
                target.flush()
            return SimpleNamespace(
                solution_status=status,
                termination_condition=condition,
                extra_info=SimpleNamespace(
                    iteration_count=iters, solver_message=solver_message
                ),
                solution_loader=SimpleNamespace(
                    load_vars=lambda: None, load_solution=lambda: None
                ),
            )

    monkeypatch.setattr(solver_runtime, "ManagedIpopt", _FakeIpopt)


def _tiny_model():
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=2.0)
    m.c = pyo.Constraint(expr=m.x == 2.0)
    return m


@pytest.mark.unit
@pytest.mark.parametrize(
    "detail_line, expected_fragment",
    [
        (_EQ_ABSENT_LINE.format(solid="Li2CO3"), "solid Li2CO3 is absent"),
        (_EQ_ABSENT_LINE.format(solid="CaSO4"), "solid CaSO4 is absent"),
        (
            "epcsaft_equilibrium failure: "
            "epcsaft_equilibrium:phase_boundary_not_differentiable:phase[0].amount[0]: "
            "phase_disappeared controls=[300.0, 100000.0]\n",
            "phase boundary",
        ),
    ],
)
def test_equilibrium_boundary_terminal_stop_explained_without_uses_engine(
    monkeypatch, tmp_path, detail_line, expected_fragment
):
    m = _tiny_model()
    log = (
        _IPOPT_BANNER
        + detail_line
        + "Error evaluating Jacobian of equality constraints at user provided starting point.\n"
        + "  No scaling factors for equality constraints computed!\n"
        + _INVALID_NUMBER_EXIT
    )
    monkeypatch.setattr(solver_runtime, "uses_engine", lambda _m: False)
    _stub_ipopt(
        monkeypatch,
        [(log, SolutionStatus.unknown, TerminationCondition.error, 0, "AMPL(522)")],
    )
    rt = SolverRuntime(tmp_path, executable="ipopt")
    run = rt.solve(m)
    assert (run.status, run.termination_condition, run.iterations) == (
        "failed",
        "error",
        0,
    )
    assert run.objective is None and run.max_residual is None
    assert not run.iterate_recovered and m.x.value == 2.0
    assert rt.property_error is None
    assert run.error is not None and run.error.code == "SOLVE_FAILED"
    assert expected_fragment in run.error.message
    assert "Initialize" in run.error.message and "Auto" in run.error.message
    assert len(run.error.message) <= 240


@pytest.mark.unit
@pytest.mark.parametrize(
    "log, condition, iters",
    [
        # Recovered trial (cutback + iteration row) ending at iteration limit.
        (
            _IPOPT_BANNER
            + _EQ_ABSENT_LINE.format(solid="Li2CO3")
            + "Warning: Cutting back alpha due to evaluation error\n"
            + "  15r 1.0709927e+00 2.94e-02 1.00e+03  -1.0 8.78e-01    -  1.90e-03 6.33e-08f 20\n"
            + "EXIT: Maximum Number of Iterations Exceeded.\n",
            TerminationCondition.iterationLimit,
            15,
        ),
        # Recovered trial (cutback + iteration row) followed by a later unrelated Invalid-number exit.
        (
            _IPOPT_BANNER
            + _EQ_ABSENT_LINE.format(solid="Li2CO3")
            + "Warning: Cutting back alpha due to evaluation error\n"
            + "   1  1.0000000e+00 1.00e-02 1.00e+00  -1.0 1.00e-01    -  1.00e+00 5.00e-01h  2\n"
            + _INVALID_NUMBER_EXIT,
            TerminationCondition.error,
            1,
        ),
        # Unrelated iteration limit with no equilibrium failure.
        (
            _IPOPT_BANNER
            + "   1  1.0000000e+00 1.00e-02 1.00e+00  -1.0 1.00e-01    -  1.00e+00 1.00e+00h  1\n"
            + "EXIT: Maximum Number of Iterations Exceeded.\n",
            TerminationCondition.iterationLimit,
            1,
        ),
        # Equilibrium failure followed by a different evaluation error before EXIT.
        (
            _IPOPT_BANNER
            + _EQ_ABSENT_LINE.format(solid="Li2CO3")
            + "epcsaft_equilibrium:invalid_input:weights must have a positive sum\n"
            + _INVALID_NUMBER_EXIT,
            TerminationCondition.error,
            0,
        ),
        # Non-Invalid-number EXIT after equilibrium failure.
        (
            _IPOPT_BANNER
            + _EQ_ABSENT_LINE.format(solid="Li2CO3")
            + "EXIT: Restoration Failed!\n",
            TerminationCondition.error,
            0,
        ),
    ],
)
def test_equilibrium_boundary_not_blamed_on_recovered_or_unrelated_failures(
    monkeypatch, tmp_path, log, condition, iters
):
    m = _tiny_model()
    monkeypatch.setattr(solver_runtime, "uses_engine", lambda _m: False)
    _stub_ipopt(
        monkeypatch,
        [(log, SolutionStatus.unknown, condition, iters, "AMPL(500)")],
    )
    run = SolverRuntime(tmp_path, executable="ipopt").solve(m)
    assert run.status == "failed" and run.error is None
    assert run.termination_condition == condition.name


@pytest.mark.unit
def test_equilibrium_boundary_does_not_leak_from_stale_prior_attempt(
    monkeypatch, tmp_path
):
    m = _tiny_model()
    monkeypatch.setattr(solver_runtime, "uses_engine", lambda _m: False)
    first_log = _IPOPT_BANNER + _EQ_ABSENT_LINE.format(solid="Li2CO3") + _INVALID_NUMBER_EXIT
    second_log = _IPOPT_BANNER + _INVALID_NUMBER_EXIT
    _stub_ipopt(
        monkeypatch,
        [
            (first_log, SolutionStatus.unknown, TerminationCondition.error, 0, None),
            (second_log, SolutionStatus.unknown, TerminationCondition.error, 0, None),
        ],
    )
    rt = SolverRuntime(tmp_path, executable="ipopt")

    def two_attempts(runtime):
        assert runtime.primary(m) == "failed"
        assert runtime.solver_error is not None
        return runtime.primary(m)

    run = rt.solve(m, operation=two_attempts)
    assert (run.status, run.termination_condition, run.error) == (
        "failed",
        "error",
        None,
    )


@pytest.mark.unit
def test_competing_errors_keep_precedence_over_equilibrium_boundary(
    monkeypatch, tmp_path
):
    m = _tiny_model()
    eq_log = _IPOPT_BANNER + _EQ_ABSENT_LINE.format(solid="Li2CO3") + _INVALID_NUMBER_EXIT
    rt = SolverRuntime(tmp_path, executable="ipopt")

    # 1. A property_error takes precedence over equilibrium solver_error.
    prop_msg = PropertyError("The heat capacity data of Benzene apply from 50 to 1000 K.")
    monkeypatch.setattr(solver_runtime, "uses_engine", lambda _m: True)
    monkeypatch.setattr(solver_runtime, "solve_error", lambda *args: prop_msg)
    _stub_ipopt(
        monkeypatch,
        [(eq_log, SolutionStatus.unknown, TerminationCondition.error, 0, None)],
    )
    run = rt.solve(m)
    assert run.status == "failed" and run.error.message == prop_msg

    # 2. A specific AMPL noSolution evaluation stop takes precedence.
    monkeypatch.setattr(solver_runtime, "uses_engine", lambda _m: False)
    ampl_log = (
        _IPOPT_BANNER
        + _EQ_ABSENT_LINE.format(solid="Li2CO3")
        + "Error evaluating constraint 1: can't evaluate sqrt'(0).\n"
    )
    _stub_ipopt(
        monkeypatch,
        [(ampl_log, SolutionStatus.noSolution, TerminationCondition.error, 0, None)],
    )
    run = rt.solve(m)
    assert run.error.message == (
        "Ipopt returned no solution. "
        "Error evaluating constraint 1: can't evaluate sqrt'(0)."
    )

    # 3. An exception raised after a failed primary() takes precedence.
    _stub_ipopt(
        monkeypatch,
        [(eq_log, SolutionStatus.unknown, TerminationCondition.error, 0, None)],
    )

    def fail_then_raise(runtime):
        assert runtime.primary(m) == "failed"
        raise ValueError("later failure")

    run = rt.solve(m, operation=fail_then_raise)
    assert run.status == "failed" and run.error.message == "later failure"
    assert run.termination_condition is None

    # 4. A wrong-branch diagnosis on an optimal solve is not replaced by a trial line.
    branch_msg = (
        "The solver converged, but not to a physical solution, because a solid "
        "is on the wrong side of saturation."
    )
    monkeypatch.setattr(solver_runtime, "branch_error", lambda _m, *_a: branch_msg)
    opt_log = (
        _IPOPT_BANNER
        + _EQ_ABSENT_LINE.format(solid="Li2CO3")
        + "EXIT: Optimal Solution Found.\n"
    )
    _stub_ipopt(
        monkeypatch,
        [
            (
                opt_log,
                SolutionStatus.optimal,
                TerminationCondition.convergenceCriteriaSatisfied,
                2,
                None,
            )
        ],
    )
    run = rt.solve(m)
    assert run.status == "failed" and run.error.message == branch_msg
    assert run.iterate_recovered and rt.solver_error is None
