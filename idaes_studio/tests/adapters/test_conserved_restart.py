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
"""A wrong solid branch next to property errors and Auto's second attempt."""

from types import SimpleNamespace

import pytest
from pyomo.environ import Objective

from idaes_studio.adapters.pipeline import run_solve_pipeline
from idaes_studio.databank.epcsaft_store import PropertyError
from idaes_studio.kernel import solver_runtime

from .test_conserved import package, runtime, tank  # noqa: F401

LIMIT = PropertyError("A stream temperature left the heat capacity range.")
WRONG_SIDE = "wrong side of saturation"
pytestmark = pytest.mark.integration


def stale(flow):
    """A solved model whose feed then crossed saturation."""
    m = tank(4 if flow < 1 else 0.5)
    m.fs.tank.state.choose()
    m.fs.tank.state.flow.fix(flow)
    m._studio_solved = True
    return m


def test_the_log_cannot_replace_the_branch_message(package, runtime, monkeypatch):
    monkeypatch.setattr(solver_runtime, "solve_error", lambda *args: LIMIT)
    engines = {"property_engines": {"props": "Engine"}}
    run = run_solve_pipeline(stale(4), runtime, pipeline="direct", **engines)
    assert WRONG_SIDE in run.error.message
    # Any other failure still gets its property explanation.
    run = runtime.solve(tank(4), operation=lambda rt: "failed", **engines)
    assert run.error.message == LIMIT


def test_a_property_error_comes_first(package, runtime, monkeypatch):
    monkeypatch.setattr(solver_runtime, "evaluation_error", lambda m: LIMIT)
    run = run_solve_pipeline(stale(4), runtime, pipeline="direct")
    assert run.status == "failed" and run.error.message == LIMIT
    assert run.termination_condition == "propertyEvaluationError"


@pytest.mark.parametrize("failures", [(3, 4), (4, 3)])
def test_sweep_keeps_each_cause_and_summarizes_the_last_failure(
    package, runtime, monkeypatch, failures
):
    m = tank(0.5)
    m.fs.tank.state.choose()
    m.objective = Objective(expr=m.fs.tank.demand)
    # Both points cross saturation, but the property check fails first at 4.
    monkeypatch.setattr(
        solver_runtime,
        "evaluation_error",
        lambda model: LIMIT if model.fs.tank.state.flow.value == 4 else None,
    )
    run = run_solve_pipeline(
        m,
        runtime,
        mode="optimize",
        sweep=dict(parameter="fs.tank.state.flow", epsilons=[*failures, 0.7]),
        initialize=False,
        pipeline="direct",
    )
    good, branch, limit = sorted(run.pareto, key=lambda point: point.epsilon)
    assert good.status == "converged" and good.snapshot
    assert branch.snapshot is limit.snapshot is None
    assert WRONG_SIDE in branch.error.message
    assert limit.error.message == LIMIT
    assert run.status == "failed" and run.error.message == run.pareto[1].error.message


def test_an_exception_after_a_branch_failure_is_the_cause(package, runtime):
    def operation(rt):
        assert rt.primary(m) == "failed" and WRONG_SIDE in rt.branch_error
        raise ValueError("later")

    m = stale(4)
    run = runtime.solve(m, operation=operation)
    assert run.error.message == "later" and run.termination_condition is None


@pytest.mark.parametrize("flow,solid", [(0.5, 0), (4, 3)])
def test_auto_switches_the_branch_on_its_second_attempt(package, runtime, flow, solid):
    m = stale(flow)
    run = run_solve_pipeline(m, runtime)
    assert run.status == "converged" and "reinitialize" in run.stages
    assert run.error is None and not run.iterate_recovered
    assert m.fs.tank.state.solid.value == pytest.approx(solid)
    assert m.fs.tank.state.flow.value == flow and m.fs.tank.state.flow.fixed


def test_a_failed_second_attempt_reports_its_cause(package, runtime):
    # The unit cannot be initialized, so the first failure is the one to explain.
    m = stale(-1)
    before = m.fs.tank.demand.value
    run = run_solve_pipeline(m, runtime)
    assert run.status == "failed" and "reinitialize_failed" in run.stages
    assert WRONG_SIDE in run.error.message
    assert run.termination_condition == "convergenceCriteriaSatisfied"
    assert not run.iterate_recovered and m.fs.tank.demand.value == before

    def infeasible(m):
        m.fs.tank.state.choose()
        m.fs.tank.demand.setub(3)

    # The branch is right now, so the second failure is something else.
    hooks = SimpleNamespace(custom_init=infeasible)
    run = run_solve_pipeline(stale(4), runtime, hooks=hooks)
    assert run.status == "infeasible" and run.error is None

    # The second attempt itself ends on the wrong branch.
    hooks = SimpleNamespace(custom_init=lambda m: None)
    m = stale(4)
    before = m.fs.tank.demand.value
    run = run_solve_pipeline(m, runtime, hooks=hooks)
    assert run.status == "failed" and WRONG_SIDE in run.error.message
    assert not run.iterate_recovered and m.fs.tank.demand.value == before

    # Initializing again stops at a property limit.
    def out_of_range(m):
        raise RuntimeError("epcsaft_property:OutsideInterval:2:1")

    hooks = SimpleNamespace(custom_init=out_of_range)
    run = run_solve_pipeline(stale(4), runtime, hooks=hooks)
    assert run.status == "failed" and "heat capacity range" in run.error.message
