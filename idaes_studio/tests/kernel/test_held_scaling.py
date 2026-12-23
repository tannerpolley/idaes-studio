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
"""A value saved outside its limits holds custom_scaling back until corrected (#52)."""

import shutil

import pyomo.environ as pyo
import pytest

pytest.importorskip("fastapi")

from idaes_studio.adapters.pipeline import run_solve_pipeline
from idaes_studio.kernel.builder import build_model
from idaes_studio.kernel.session import KernelSession
from idaes_studio.kernel.solver_runtime import SolverRuntime
from idaes_studio.workspace import (
    FlowsheetDocument,
    load_flowsheet,
    save_flowsheet_atomic,
)

from .test_session import HOOKS, call, rollback_state

# fs.t is in no constraint, so Pyomo's own check never sees it. The hook fails
# outside the limits, as the HDA example does, and can run only once: a second
# fs.runs is an error. It also rewrites a constraint, which a checkpoint cannot
# undo. Solves are direct because "auto" runs the hook again.
MODEL = HOOKS + "    m.fs.t = pyo.Var(initialize=800, bounds=(770, 835))\n"
SCALING = """
from idaes.core.scaling import set_scaling_factor
def custom_scaling(m):
    t = m.fs.t
    if t.fixed and not t.lb <= t.value <= t.ub:
        raise ValueError("trivially infeasible")
    if m.fs.component("cap") is not None:
        raise ValueError("scaled after the inequalities")
    m.fs.runs = pyo.Param(initialize=m.fs.y.value)
    set_scaling_factor(m.fs.x, 0.1)
    m.fs.balance.set_value(10 * m.fs.x == 10 * m.fs.y)
    if m.fs.t.value == 801:
        raise ValueError("broken hook")
    m.fs.y.set_value(3)
"""
HIGH = "fs.t is fixed at 877.5, above its upper limit of 835."
needs_ipopt = pytest.mark.skipif(not shutil.which("ipopt"), reason="needs ipopt")


def spec(value):
    return dict(op="set_spec", target="t", value=value)


def save(root, *specs, hooks=MODEL + SCALING, **fields):
    (root / "hooks.py").write_text(hooks)
    doc = FlowsheetDocument(specs=[dict(target="x", value=4), *specs], **fields)
    save_flowsheet_atomic(root, doc)
    return root


def patch(session, *ops, dry_run=False):
    return call(
        session, "apply_patch", expected_rev=session.rev, ops=list(ops), dry_run=dry_run
    )


def limits(reply):
    assert reply.ok, reply
    return [w for w in reply.result["warnings"] if " limit of " in w]


def scaled(session):
    return session.model.fs.component("runs") is not None


def assert_projection_is_current(session):
    fresh = session._capture(
        session.model,
        session.document,
        session.rev,
        session.state_seq,
        session.struct_hash,
    ).read()
    assert session.projection.variables == fresh.variables
    assert session.projection.equations == fresh.equations


@pytest.mark.component
@pytest.mark.parametrize(
    "specs, bounds, warning",
    [
        ([spec(877.5)], (770, 835), HIGH),
        ([spec(700)], (770, 835), "fs.t is fixed at 700, below its lower limit of 770."),
        (
            [spec(810), dict(op="set_bounds", target="t", lb=770, ub=790)],
            (770, 790),
            "fs.t is fixed at 810, above its upper limit of 790.",
        ),
    ],
)
def test_reopen_and_correct(studio_project_dir, specs, bounds, warning):
    path = save(studio_project_dir, *specs) / "flowsheet.yaml"
    saved = path.read_bytes()
    session = KernelSession(studio_project_dir)
    t = session.model.fs.t
    assert (t.value, t.fixed, t.bounds) == (specs[0]["value"], True, bounds)
    shown = next(v for v in session.projection.variables if v.name == "fs.t")
    assert (shown.value, shown.lb, shown.ub) == (t.value, *bounds)
    assert path.read_bytes() == saved and not scaled(session)

    other = dict(op="set_spec", target="x", value=5)
    assert limits(patch(session, other)) == [warning]
    before = rollback_state(session)
    balance = str(session.model.fs.balance.expr)
    assert limits(patch(session, spec(780), dry_run=True)) == []
    assert rollback_state(session) == before
    assert str(session.model.fs.balance.expr) == balance

    assert limits(patch(session, spec(780))) == []
    assert scaled(session) and session.model.fs.y.value == 3
    assert_projection_is_current(session)
    session.model.fs.y.set_value(5)
    # Scaling does not run again, even after another excursion.
    for value in (877.5, 785):
        assert patch(session, spec(value)).ok
    assert session.model.fs.y.value == 5
    session = KernelSession(studio_project_dir)
    assert scaled(session) and session.model.fs.t.value == 785


@pytest.mark.component
@pytest.mark.parametrize(
    "op",
    [
        dict(op="set_bounds", target="t", lb=770, ub=900),
        dict(op="unfix_spec", target="t"),
        dict(op="remove_spec", target="t"),
    ],
)
def test_other_corrections_refresh_the_projection(studio_project_dir, op):
    session = KernelSession(save(studio_project_dir, spec(877.5)))
    assert limits(patch(session, op)) == []
    assert scaled(session)
    assert_projection_is_current(session)


@pytest.mark.component
@pytest.mark.parametrize(
    "method, params",
    [
        ("solve", {}),
        ("solve", dict(pipeline="direct")),
        ("solve", dict(pipeline="guided")),
        (
            "solve",
            dict(pipeline="homotopy", homotopy=dict(variables=["fs.x"], targets=[5])),
        ),
        ("solve", dict(sweep=dict(parameter="fs.x", epsilons=[5]))),
        ("solve", dict(mode="optimize")),
        ("initialize", {}),
    ],
)
def test_run_is_refused_while_scaling_waits(studio_project_dir, method, params):
    save(studio_project_dir, spec(877.5), optimization=OPTIMIZATION)
    session = KernelSession(studio_project_dir)
    before = rollback_state(session)["variables"]
    reply = call(session, method, wait=True, **params)
    assert reply.ok and reply.result["status"] == "failed", reply
    assert HIGH in reply.result["error"]["message"]
    assert not scaled(session)
    values = {v.name: v.value for v in session.model.component_data_objects(pyo.Var)}
    assert values == {name: state[4] for name, state in before.items()}


OPTIMIZATION = dict(
    objective=dict(target="t", sense="maximize"),
    decisions=["t"],
    inequalities=[dict(name="cap", target="t", sense="<=", value=820)],
)


@needs_ipopt
@pytest.mark.component
def test_released_decision_is_not_optimized_unscaled(studio_project_dir):
    save(studio_project_dir, spec(877.5), mode="optimize", optimization=OPTIMIZATION)
    session = KernelSession(studio_project_dir)
    assert not session.model.fs.t.fixed
    # Nothing is fixed outside its limits now, yet Run is refused, so say why.
    other = dict(op="scale_spec", target="y", factor=1)
    assert limits(patch(session, other)) == [HIGH]
    reply = call(session, "solve", wait=True, pipeline="direct")
    assert HIGH in reply.result["error"]["message"]

    assert limits(patch(session, spec(810))) == []
    assert scaled(session)
    reply = call(session, "solve", wait=True, pipeline="direct")
    assert reply.result["status"] == "converged", reply
    assert session.model.fs.t.value == pytest.approx(820)
    # A session that has been scaled still accepts the same document.
    assert limits(patch(session, spec(877.5))) == []
    reply = call(session, "solve", wait=True, pipeline="direct")
    assert reply.result["status"] == "converged", reply


@needs_ipopt
@pytest.mark.component
def test_project_without_a_scaling_hook_still_runs(studio_project_dir):
    session = KernelSession(save(studio_project_dir, spec(877.5), hooks=MODEL))
    reply = call(session, "solve", wait=True, pipeline="direct")
    assert reply.result["status"] == "converged", reply


@pytest.mark.component
def test_solve_outside_the_session_is_refused(studio_project_dir):
    # Costing builds its own model and uses the same runtime.
    root = save(studio_project_dir, spec(877.5))
    model = build_model(load_flowsheet(root / "flowsheet.yaml"), root)
    run = run_solve_pipeline(model, SolverRuntime(root), pipeline="direct")
    assert run.status == "failed" and HIGH in run.error.message


@pytest.mark.component
def test_scaling_error_is_reported_and_retried(studio_project_dir):
    session = KernelSession(save(studio_project_dir, spec(877.5)))
    before = rollback_state(session)
    balance = str(session.model.fs.balance.expr)
    for dry_run in (True, False):
        reply = patch(session, spec(801), dry_run=dry_run)
        assert not reply.ok and "broken hook" in reply.error.message
        assert rollback_state(session) == before
        assert str(session.model.fs.balance.expr) == balance
        assert session.rev == session.state_seq == 0
    assert patch(session, spec(810)).ok and scaled(session)

    save(studio_project_dir, spec(801))
    with pytest.raises(ValueError, match="broken hook"):
        KernelSession(studio_project_dir)


@pytest.mark.component
def test_equipment_changes_while_outside_limits(studio_project_dir):
    unit = dict(op="add_unit", name="H", type_id="idaes.core:UnitModelBlock")
    session = KernelSession(save(studio_project_dir, spec(810)))
    session.model.fs.y.set_value(4)
    assert limits(patch(session, spec(877.5))) == [HIGH]
    before = rollback_state(session)
    assert limits(patch(session, unit, dry_run=True)) == [HIGH]
    assert rollback_state(session) == before
    assert limits(patch(session, unit)) == [HIGH]
    # The rebuilt model keeps the solved value but is not scaled yet.
    assert session.model.fs.y.value == 4 and not scaled(session)

    # Correct with a second equipment change in one edit. The start prepared by
    # the hook must survive, not the values of the model that was never scaled.
    second = dict(unit, name="H2")
    assert limits(patch(session, second, spec(810))) == []
    assert scaled(session) and session.model.fs.y.value == 3

    # A plain correction also scales a new model (y = 2), not the solved values:
    # factors taken from those differ from the ones a reopened project gets.
    session.model.fs.y.set_value(4)
    assert limits(patch(session, spec(877.5), dict(unit, name="H3"))) == [HIGH]
    assert session.model.fs.y.value == 4
    assert limits(patch(session, spec(810))) == []
    assert session.model.fs.runs.value == 2 and session.model.fs.y.value == 3
