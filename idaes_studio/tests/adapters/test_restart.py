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
import shutil
from types import SimpleNamespace

import pyomo.environ as pyo
import pytest

from idaes_studio import examples
from idaes_studio.adapters.pipeline import _solve_or_reinitialize, run_solve_pipeline
from idaes_studio.databank.epcsaft_store import solve_error
from idaes_studio.kernel.checkpoint import capture_checkpoint
from idaes_studio.kernel.ipc import KernelClient
from idaes_studio.kernel.solver_runtime import SolverRuntime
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

    def prepare(force=False):
        starts.append(m.x.value)
        forced.append(force)
        m.x.set_value(99)

    def solve():
        outcome = outcomes[len(starts) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        rt.termination = outcome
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
    except RuntimeError as exc:
        status = str(exc)
    # The second attempt never sees the values that the first one left.
    assert starts == [1] * len(starts) and forced == [False, True][: len(starts)]
    return SimpleNamespace(
        status=status, n=len(starts), stages=stages, error=rt.property_error, x=m.x.value
    )


@pytest.mark.unit
@pytest.mark.parametrize("first", ["failed", "infeasible", RuntimeError("no solution")])
def test_one_retry(first):
    run = attempts([first, "converged"])
    assert (run.status, run.n, run.x) == ("converged", 2, 99)
    assert run.stages[0].startswith("restart_") and run.stages[1] == "reinitialize"
    run = attempts([first, "infeasible"])
    assert (run.status, run.n, run.x) == ("infeasible", 2, 1)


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
    run = attempts(["infeasible", RuntimeError("no solution")])
    assert (run.status, run.error) == ("infeasible", None)


@pytest.mark.component
def test_specification_error_is_not_retried(tmp_path):
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=1)
    m.y = pyo.Var(initialize=1)
    m.balance = pyo.Constraint(expr=m.x == m.y)
    m._studio_solved = True
    run = run_solve_pipeline(m, SolverRuntime(tmp_path, executable="ipopt"))
    assert "degrees of freedom" in run.error.message and run.stages == ["precheck"]


@pytest.mark.integration
@pytest.mark.solver
def test_edit_across_a_phase_boundary(tmp_path):
    """Peng–Robinson: the vapor disappears at a higher pressure and 360 K."""
    source = Path(examples.__file__).parent / "epcsaft_flash" / "flowsheet.yaml"
    init_project(tmp_path / "p")
    shutil.copy(source, tmp_path / "p")
    doc = load_flowsheet(tmp_path / "p")
    outlet = next(s for s in doc.specs if s.target == "HEATER.outlet.temperature[0]")
    outlet.value = 368
    doc.property_packages["thermo"].config["$databank"].update(
        method="peng_robinson",
        bounds={"temperature": [298.15, 353, 500]},
        bips=[dict(pair=["c_1_propanol", "benzene"], kij=0)],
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

        def run(**options):
            result = call("solve", **options)
            return result, call("exec_kernel_python", code=read)["result"]

        first, solved = run(pipeline="auto")
        assert first["status"] == "converged" and solved[0] > 0.01
        call("snapshot_manage", action="save", name="solved")
        targets = {"HEATER.outlet.temperature[0]": 360}
        targets.update({f"FEED_{i}.pressure[0]": 8e5 for i in (1, 2)})
        edits = [dict(op="set_spec", target=t, value=v) for t, v in targets.items()]
        call("apply_patch", expected_rev=0, ops=edits)
        direct, values = run(pipeline="direct")
        assert direct["status"] == "infeasible" and values == solved
        assert "reinitialize" not in direct["run"]["stages"]
        auto, (vapor, duty) = run(pipeline="auto")
        assert auto["status"] == "converged" and vapor < 1e-4
        stages = auto["run"]["stages"]
        assert stages.count("reinitialize") == 1
        assert "restart_infeasible_locallyInfeasible" in stages
        # A snapshot brings back scaling factors of an earlier run. Another retry
        # must recognize them as its own.
        call("snapshot_manage", action="restore", name="solved")
        call("apply_patch", expected_rev=1, ops=edits)
        again, values = run(pipeline="auto")
        assert again["status"] == "converged"
        assert again["run"]["iterations"] == auto["run"]["iterations"]
        assert values[1] == pytest.approx(duty, rel=1e-9)
    with KernelClient(tmp_path / "p", allow_exec=True) as client:
        fresh, (_, expected) = run(pipeline="auto")
        assert fresh["status"] == "converged"
        assert "reinitialize" not in fresh["run"]["stages"]
    assert duty == pytest.approx(expected, rel=1e-5)
