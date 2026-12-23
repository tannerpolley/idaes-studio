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
"""Auto solves from the last solution and initializes once more if that fails."""

from pathlib import Path
from types import SimpleNamespace

import pyomo.environ as pyo
import pytest

pytest.importorskip("fastapi")
from idaes_studio import examples
from idaes_studio.adapters.pipeline import _solve_or_reinitialize, run_solve_pipeline
from idaes_studio.databank.epcsaft_store import solve_error
from idaes_studio.kernel.checkpoint import capture_checkpoint
from idaes_studio.kernel.ipc import KernelClient
from idaes_studio.kernel.solver_runtime import SolverRuntime
from idaes_studio.server.service import _solve_facts
from idaes_studio.workspace import init_project, load_flowsheet, save_flowsheet_atomic

PHASE = "epcsaft_property:branch_mismatch:requested=1:returned=0:T=310:P=%g:stable"
RANGE = "epcsaft_property:OutsideInterval:2:1: thermochemistry interval at T=1050 K"


def attempts(outcomes, *, outlet=1e6):
    """Run the rule on a pressure drop with given results of the two attempts."""
    m = pyo.ConcreteModel()
    m.T = pyo.Var(initialize=310, units=pyo.units.K)
    m.inlet = pyo.Var(initialize=1e6, units=pyo.units.Pa)
    m.outlet = pyo.Var(initialize=outlet, units=pyo.units.Pa)
    m.x = pyo.Var(initialize=1)
    m.T.fix()
    m.inlet.fix()
    m.same = pyo.Constraint(expr=m.outlet == m.inlet)
    starts, forced, stages = [], [], []
    rows = ["first", "second"]

    def prepare(force=False):
        starts.append(m.x.value)
        forced.append(force)
        m.x.set_value(99)

    def solve():
        outcome = outcomes[len(starts) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        rt.termination, rt.last_row = outcome, rows[len(starts) - 1]
        return outcome

    rt = SimpleNamespace(
        checkpoint=capture_checkpoint(m),
        stage=stages.append,
        log_offset=lambda: 0,
        log_text=lambda offset: "",
        property_error=None,
        termination=None,
    )
    try:
        status = _solve_or_reinitialize(m, rt, prepare, solve)
    except (RuntimeError, TypeError) as exc:
        status = str(exc)
    # The second attempt never sees the values that the first one left.
    assert starts == [1] * len(starts) and forced == [False, True][: len(starts)]
    return SimpleNamespace(
        status=status,
        n=len(starts),
        stages=stages,
        error=rt.property_error,
        x=m.x.value,
        termination=rt.termination,
        row=rt.last_row,
    )


@pytest.mark.unit
@pytest.mark.parametrize("first", ["failed", "infeasible", RuntimeError("no solution")])
def test_one_retry(first):
    run = attempts([first, "converged"])
    assert (run.status, run.n, run.x) == ("converged", 2, 99)
    assert run.stages[0].startswith("restart_") and run.stages[1] == "reinitialize"
    run = attempts([first, "infeasible"])
    assert (run.status, run.n, run.x) == ("infeasible", 2, 1)
    assert (run.termination, run.row) == ("infeasible", "second")


@pytest.mark.unit
@pytest.mark.parametrize("first", ["converged", "cancelled", "timeout"])
def test_no_retry(first):
    run = attempts([first])
    assert (run.status, run.n, run.stages) == (first, 1, [])


@pytest.mark.unit
@pytest.mark.parametrize(
    "failure, outlet, n",
    [
        # The specifications set this state, whatever the outlet still has.
        (PHASE % 1e6, 1e6, 1),
        (PHASE % 1e6, 1e5, 1),
        # The outlet still has the pressure of the last solution.
        (PHASE % 1e5, 1e5, 2),
        (RANGE, 1e5, 1),
    ],
)
def test_engine_error_is_retried_only_if_the_start_caused_it(failure, outlet, n):
    run = attempts([RuntimeError(failure), "infeasible"], outlet=outlet)
    assert run.n == n
    if n == 1:
        assert run.status == "failed" and run.error == solve_error("", raised=failure)


@pytest.mark.unit
def test_the_more_useful_error_is_reported():
    stale, current = PHASE % 1e5, PHASE % 1e6
    run = attempts([RuntimeError(stale), RuntimeError(current)], outlet=1e5)
    assert "1000000 Pa" in run.error
    # Without a cause in the second attempt, the first one counts, but the
    # pressure in it belongs to the last solution.
    run = attempts([RuntimeError(stale), RuntimeError("no solution")], outlet=1e5)
    assert "no distinct vapor" in run.error and "Pa" not in run.error
    assert run.stages[-1] == "reinitialize_failed"
    for failure in (RuntimeError("no solution"), TypeError("no initializer")):
        run = attempts(["infeasible", failure])
        assert (run.status, run.error) == ("infeasible", None)
        # The outcome is that of the attempt that it describes.
        assert (run.termination, run.row) == ("infeasible", "first")


@pytest.mark.component
def test_specification_error_is_not_retried(tmp_path):
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=1)
    m.y = pyo.Var(initialize=1)
    m.balance = pyo.Constraint(expr=m.x == m.y)
    m._studio_solved = True
    run = run_solve_pipeline(m, SolverRuntime(tmp_path, executable="ipopt"))
    assert "degrees of freedom" in run.error.message and run.stages == ["precheck"]


def _cubic(custom_init):
    """After the edit, only the root near -2.1 is left, far from the last solution."""
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=2)
    m.c = pyo.Param(initialize=-2, mutable=True)
    m.eq = pyo.Constraint(expr=m.x**3 - 3 * m.x + m.c == 0)
    m._studio_solved = True
    m.c.set_value(3)
    return m, SimpleNamespace(custom_init=custom_init)


@pytest.mark.component
@pytest.mark.solver
def test_retry_with_the_solver(tmp_path):
    runtime = SolverRuntime(tmp_path)
    m, hooks = _cubic(lambda m: m.x.set_value(-3))
    run = run_solve_pipeline(m, runtime, hooks=hooks)
    assert run.status == "converged" and m.x.value == pytest.approx(-2.1038, abs=1e-4)
    assert run.termination_condition == "convergenceCriteriaSatisfied"
    assert _solve_facts(run)["termination_condition"] == run.termination_condition
    # Two solves ran, so no single iteration count describes the run.
    assert _solve_facts(run)["iterations"] is None
    m, hooks = _cubic(lambda m: None)
    run = run_solve_pipeline(m, runtime, hooks=hooks)
    facts = _solve_facts(run)
    assert run.status == "infeasible" and m.x.value == 2
    assert facts["termination_condition"] == "locallyInfeasible"
    assert facts["primal_infeasibility"] > 0.01 and not facts["iterate_recovered"]


@pytest.mark.component
@pytest.mark.solver
@pytest.mark.parametrize("status", ["cancelled", "timeout"])
def test_stop_during_the_retry(status, tmp_path):
    runtime = SolverRuntime(tmp_path)

    def stop(m):
        m.x.set_value(99)
        if status == "cancelled":
            runtime.cancel_file.touch()
        else:
            runtime.deadline = 0
        raise RuntimeError("no solution")

    m, hooks = _cubic(stop)
    run = run_solve_pipeline(m, runtime, hooks=hooks)
    assert (run.status, run.termination_condition, run.error) == (status, status, None)
    assert "reinitialize" in run.stages and m.x.value == 2
    # The failed first attempt is not the outcome, and its values were not kept.
    assert _solve_facts(run) == dict(
        termination_condition=status,
        iterations=None,
        primal_infeasibility=None,
        iterate_recovered=False,
    )


@pytest.mark.component
@pytest.mark.solver
def test_exception_after_a_solve_has_no_termination(tmp_path):
    m, _ = _cubic(None)
    m.x.set_value(-3)

    def operation(rt):
        assert rt.primary(m) == "converged"
        raise RuntimeError("a later step failed")

    run = SolverRuntime(tmp_path).solve(m, operation=operation)
    assert run.status == "failed" and run.error.message == "a later step failed"
    facts = _solve_facts(run)
    assert facts["termination_condition"] is facts["iterations"] is None


@pytest.mark.integration
@pytest.mark.solver
def test_edit_across_a_phase_boundary(tmp_path):
    """Peng–Robinson: Guided solves an edit that Auto cannot, from any earlier scaling."""
    source = Path(examples.__file__).parent / "epcsaft_flash" / "flowsheet.yaml"
    init_project(tmp_path / "p")
    text = source.read_text().replace("c_1_propanol", "toluene")
    (tmp_path / "p" / "flowsheet.yaml").write_text(text)
    doc = load_flowsheet(tmp_path / "p")
    outlet = next(s for s in doc.specs if s.target == "HEATER.outlet.temperature[0]")
    outlet.value = 368
    doc.property_packages["thermo"].config["$databank"].update(
        method="peng_robinson",
        bounds={"temperature": [298.15, 368, 500]},
        bips=[dict(pair=["toluene", "benzene"], kij=0)],
    )
    save_flowsheet_atomic(tmp_path / "p", doc)
    read = """
s = fs.FLASH.control_volume.properties_out[0]
result = [s.phase_frac["Vap"].value, fs.HEATER.heat_duty[0].value]
"""
    with KernelClient(tmp_path / "p", allow_exec=True) as client:

        def call(method, **params):
            reply = client.request(method, params, timeout=120)
            assert reply.ok, reply.error
            return reply.result

        def run(pipeline):
            result = call("solve", pipeline=pipeline)
            return result, call("exec_kernel_python", code=read)["result"]

        first, solved = run("auto")
        assert first["status"] == "converged" and solved[0] > 0.01
        call("snapshot_manage", action="save", name="solved")
        targets = {"HEATER.outlet.temperature[0]": 360}
        targets.update({f"FEED_{i}.pressure[0]": 8e5 for i in (1, 2)})
        edits = [dict(op="set_spec", target=t, value=v) for t, v in targets.items()]
        call("apply_patch", expected_rev=0, ops=edits)
        auto, values = run("auto")
        assert auto["status"] in ("failed", "infeasible") and values == solved
        assert auto["run"]["stages"].count("reinitialize") == 1
        assert auto["run"]["termination_condition"]
        guided, (vapor, duty) = run("guided")
        assert guided["status"] == "converged" and vapor < 1e-6
        # The snapshot brings back the factors of the first run.
        call("snapshot_manage", action="restore", name="solved")
        call("apply_patch", expected_rev=1, ops=edits)
        again, values = run("guided")
        assert again["status"] == "converged"
        assert values[1] == pytest.approx(duty, rel=1e-8)
