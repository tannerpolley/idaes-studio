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
"""Exercise transactions and the worker over an actual Unix socket pair."""

import shutil

import pyomo.environ as pyo
import pytest

pytest.importorskip("fastapi")

from idaes_studio import databank
from idaes_studio.contracts.kernel_msgs import KernelRequest
from idaes_studio.kernel import KernelClient
from idaes_studio.kernel.session import KernelSession
from idaes_studio.kernel.specs import apply_specs
from idaes_studio.workspace import FlowsheetDocument, save_flowsheet_atomic

HOOKS = """import pyomo.environ as pyo
def post_build(m):
    m.fs.x = pyo.Var(initialize=4)
    m.fs.y = pyo.Var(initialize=2)
def custom_constraints(m):
    m.fs.balance = pyo.Constraint(expr=m.fs.x == m.fs.y)
"""


@pytest.fixture
def project(studio_project_dir):
    (studio_project_dir / "hooks.py").write_text(HOOKS)
    save_flowsheet_atomic(
        studio_project_dir, FlowsheetDocument(specs=[dict(target="x", value=4)])
    )
    return studio_project_dir


def call(session, method, **params):
    return session.handle(
        KernelRequest(type="request", request_id="test", method=method, params=params)
    )


@pytest.mark.component
def test_patch_atomicity(project, monkeypatch):
    session = KernelSession(project)
    model, document = session.model, session.document
    path = project / "flowsheet.yaml"
    path.write_bytes(b"# existing comments\n" + path.read_bytes())
    original = path.read_bytes()
    start = session.projection
    assert start.dof == 0
    unfix = dict(op="unfix_spec", target="x")

    def unchanged():
        assert model is session.model and document is session.document
        assert model.fs.x.fixed and model.fs.x.value == 4
        assert model.fs.y.value == 2 and model.fs.y.bounds == (None, None)
        assert session.projection == start
        assert path.read_bytes() == original
        assert session.rev == session.state_seq == 0

    for ops in [
        [unfix, dict(op="set_spec", target="unknown", value=8)],
        [
            dict(op="set_bounds", target="y", lb=1, ub=7),
            dict(op="set_mode", mode="optimize"),
        ],
        [
            dict(op="scale_spec", target="x", factor=10),
            dict(op="set_spec", target="y", value=4, units="K"),
        ],
        [
            dict(op="add_unit", name="H", type_id="idaes.core:UnitModelBlock"),
            dict(op="add_arc", name="bad", source="H.outlet", destination="y"),
        ],
    ]:
        failed = call(session, "apply_patch", expected_rev=0, ops=ops)
        assert not failed.ok, failed
        assert (
            model.component("dual") is None
            and model.fs.component("scaling_factor") is None
        )
        unchanged()

    preview = call(session, "apply_patch", expected_rev=0, ops=[unfix], dry_run=True)
    assert preview.ok and (
        preview.result["dof_before"],
        preview.result["dof_after"],
    ) == (0, 1)
    assert preview.result["warnings"]
    unchanged()

    def fail_write(*args):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr("idaes_studio.kernel.session.save_flowsheet_atomic", fail_write)
        failed = call(session, "apply_patch", expected_rev=0, ops=[unfix])
        assert not failed.ok and "disk full" in failed.error.message
        unchanged()
    commit = call(session, "apply_patch", expected_rev=0, ops=[unfix])
    assert commit.ok and session.model is model and not model.fs.x.fixed
    assert session.rev == session.state_seq == 1
    assert (
        call(session, "apply_patch", expected_rev=0, ops=[unfix]).error.code
        == "REV_CONFLICT"
    )
    layout = call(
        session,
        "apply_patch",
        expected_rev=0,
        ops=[dict(op="update_canvas_layout", layout={"x": 2})],
    )
    assert layout.ok and session.rev == 1 and session.state_seq == 1
    assert session.document.canvas == {"x": 2}
    assert session.model is model


@pytest.mark.component
def test_exec_and_snapshots(project):
    denied = call(KernelSession(project), "exec_kernel_python", code="m.fs.x.fix(9)")
    assert not denied.ok and denied.error.code == "EXEC_DISABLED"
    session = KernelSession(project, allow_exec=True)
    model = session.model
    reply = call(
        session,
        "exec_kernel_python",
        commit_mode="rollback",
        code="m.fs.x.fix(8)\nm.fs.del_component('balance')\nresult = m.fs.x.value",
    )
    assert reply.ok and reply.result["result"] == 8
    assert reply.result["spec_drift"] == [
        dict(target="fs.x", field="value", expected=4, actual=8)
    ]
    assert model.fs.x.value == 4 and model.fs.balance.active and model is session.model
    assert session.state_seq == 0
    assert call(session, "snapshot_manage", action="save", name="start").ok
    assert call(
        session, "exec_kernel_python", commit_mode="keep", code="fs.y.set_value(99)"
    ).ok
    assert session.model.fs.y.value == 99 and session.state_seq == 1
    failure = call(
        session,
        "exec_kernel_python",
        commit_mode="keep",
        code="fs.y.fix(77)\nraise ValueError('bad')",
    )
    assert (
        not failure.ok
        and session.model.fs.y.value == 99
        and not session.model.fs.y.fixed
    )
    assert call(session, "snapshot_manage", action="restore", name="start").ok
    assert session.model.fs.y.value == 2 and session.state_seq == 2
    assert call(session, "run_diagnostics", checks=["dm"]).result["report"]["dof"] == 0
    assert (
        call(session, "export_python").ok and (project / "export_flowsheet.py").exists()
    )
    assert call(session, "catalog_search", query="Heater").result["total"] > 0


@pytest.mark.integration
def test_ipc_noise(project):
    noise = "noise\x00\xff" * 1000
    code = f"import sys,os\nprint({noise!r})\nprint({noise!r},file=sys.stderr)\nos.write(1,b'raw-out')\nos.write(2,b'raw-err')\n"
    (project / "hooks.py").write_text(code + HOOKS)
    with KernelClient(project, allow_exec=True, generation=7) as client:
        assert client.hello.generation == 7 and client.process.pid == client.hello.pid
        response = client.request("exec_kernel_python", {"code": code}, timeout=10)
        assert (
            response.ok
            and response.result["stdout"] == response.result["stderr"] == noise + "\n"
        )
        assert client.request("get_projection").result["dof"] == 0
        assert client.request("status").result["pid"] == client.hello.pid
        assert client.request(
            "exec_kernel_python",
            {"code": "while True: pass", "timeout_s": 0.1},
            timeout=5,
        ).error
        assert client.request("hello").ok
    assert client.process.returncode == 0
    log = (project / ".idaes-studio/kernel.log").read_bytes()
    assert log.count(noise.encode()) == 4
    assert log.count(b"raw-out") == log.count(b"raw-err") == 2


@pytest.mark.integration
def test_worker_cancel_live_solve(project):
    if not shutil.which("ipopt"):
        pytest.skip("Requires IPOPT")
    (project / "hooks.py").write_text(
        "import pyomo.environ as pyo\n"
        "def post_build(m):\n"
        "    m.fs.x = pyo.Var(range(1500), initialize=-1.2)\n"
        "def objective(m):\n"
        "    x = m.fs.x\n"
        "    return sum(100*(x[i+1]-x[i]**2)**2+(1-x[i])**2 for i in range(1499))\n"
    )
    save_flowsheet_atomic(project, FlowsheetDocument(mode="optimize"))
    with KernelClient(project) as client:
        before = client.request("get_projection").result
        future = client.submit(
            "solve", {"job_id": "live", "pipeline": "direct"}, request_id="solving"
        )
        kinds = set()
        while "solve_iteration" not in kinds:
            event = client.events.get(timeout=30)
            assert event.request_id == "solving"
            assert event.event != "job_finished", event
            kinds.add(event.event)
        assert {"progress", "solve_stage_changed"} <= kinds
        assert client.request("status").result["stale_while_running"]
        assert client.request("apply_patch", {}).error.code == "JOB_RUNNING"
        cancelled = client.request("cancel_job", {"job_id": "live"}, timeout=3)
        assert (
            cancelled.result["cancelled"] and not cancelled.result["iterate_recovered"]
        )
        result = future.result(timeout=5)
        assert (
            result.result["status"] == "cancelled"
            and not result.result["run"]["iterate_recovered"]
        )
        assert client.request("get_projection").result == before
        assert (
            client.request("inspect_model", {"target": "variables", "limit": 1}).result[
                "projection"
            ]["variables"][0]["value"]
            == -1.2
        )


@pytest.mark.integration
def test_initialize_and_solve(project):
    if not shutil.which("ipopt"):
        pytest.skip("Requires IPOPT")
    (project / "hooks.py").write_text(
        HOOKS + "\ndef custom_init(m):\n    m.fs.y.set_value(3)\n"
    )
    session = KernelSession(project)
    result = call(session, "initialize", strategy="hook")
    assert result.result["status"] == "converged", result
    assert session.model.fs.y.value == 3 and session.state_seq == 1
    result = call(session, "solve", pipeline="direct")
    assert result.result["status"] == "converged", result
    assert session.model.fs.y.value == pytest.approx(4) and session.state_seq == 2


@pytest.mark.component
def test_in_place_optimization_and_failed_edit(project):
    session = KernelSession(project)
    m = session.model
    result = call(
        session,
        "apply_patch",
        expected_rev=0,
        ops=[
            dict(op="add_decision", target="x"),
            dict(op="set_objective", target="x", sense="maximize"),
            dict(op="add_inequality", name="cap", target="y", sense="<=", value=8),
            dict(op="set_mode", mode="optimize"),
        ],
    )
    assert result.ok and result.result["dof_after"] == 1
    assert m is session.model and not m.fs.x.fixed and m.fs.cap.active
    m.fs.x.set_value(6)
    assert call(
        session,
        "apply_patch",
        expected_rev=1,
        ops=[dict(op="set_bounds", target="y", lb=0, ub=9)],
    ).ok
    assert m.fs.x.value == 6
    objective, cap, dual = m.objective, m.fs.cap, m.dual
    dual[cap] = 1.25
    bad = call(
        session,
        "apply_patch",
        expected_rev=2,
        ops=[
            dict(op="remove_inequality", name="cap"),
            dict(op="set_objective", target="unknown"),
        ],
    )
    assert not bad.ok and session.rev == 2
    assert m.objective is objective and m.fs.cap is cap and m.dual is dual
    assert dual[cap] == 1.25 and not m.fs.x.fixed and m.fs.x.value == 6
    assert call(
        session,
        "apply_patch",
        expected_rev=2,
        ops=[dict(op="set_mode", mode="simulate")],
    ).ok
    assert m.fs.x.fixed and m.fs.x.value == 4 and m.fs.component("cap") is None


@pytest.mark.component
def test_reload_transfer_and_detached_cache(project):
    session = KernelSession(project)
    snapshot = session.projection
    snapshot.variables.clear()
    assert len(session.projection.variables) == 2
    session.model.fs.y.set_value(77)
    values = call(session, "export_values").result
    candidate = KernelSession(project, generation=1, rev=2, state_seq=3)
    report = call(candidate, "import_values", variables=values)
    assert report.result == {"loaded": 1, "missing": [], "skipped": ["fs.x"]}
    assert candidate.model.fs.y.value == 77 and candidate.state_seq == 4


@pytest.mark.component
def test_rollback_keeps_assigned_bounds(project):
    (project / "hooks.py").write_text(
        HOOKS + "    m.fs.bound = pyo.Param(mutable=True, initialize=7)\n"
        "    m.fs.y.setub(m.fs.bound)\n"
        "    kPa, Pa = pyo.units.kPa, pyo.units.Pa\n"
        "    m.fs.low = pyo.Param(mutable=True, initialize=1, units=kPa)\n"
        "    m.fs.p = pyo.Var(domain=pyo.PositiveReals, initialize=5000, units=Pa)\n"
        "    m.fs.p.setlb(m.fs.low)\n"
        "    m.fs.free = pyo.Var(domain=pyo.UnitInterval, initialize=0.5)\n"
    )
    session = KernelSession(project)
    fs = session.model.fs
    bounds = dict(op="set_bounds", target="y", lb=0, ub=5)
    missing = dict(op="set_spec", target="missing", value=1)
    for ops, dry_run in [([bounds], True), ([bounds, missing], False)]:
        result = call(session, "apply_patch", expected_rev=0, ops=ops, dry_run=dry_run)
        assert result.ok == dry_run, result
        if not dry_run:
            assert "'missing'" in result.error.message
        fs.bound.set_value(8)
        fs.low.set_value(2)
        assert fs.y.bounds == (None, 8)
        assert fs.p.lb == pytest.approx(2000)
        fs.bound.set_value(7)
        fs.low.set_value(1)
    # The domain still applies, but it was never written in as a bound.
    assert fs.free.bounds == (0, 1)
    fs.free.domain = fs.p.domain = pyo.Reals
    assert fs.free.bounds == (None, None)
    assert fs.p.lb == pytest.approx(1000)


def rollback_state(session):
    """Everything a dry run or rejected edit must leave alone."""
    m = session.model
    return dict(
        # Identity of the assigned expressions, not only their current values.
        variables={
            v.name: (id(v), id(v._lb), id(v._ub), v.bounds, v.value, v.fixed)
            for v in m.component_data_objects(pyo.Var)
        },
        components={c.name: id(c) for c in m.component_objects()},
        scaling={
            (s.name, c.name): x
            for s in m.component_objects(pyo.Suffix)
            for c, x in s.items()
        },
        overrides=(id(m._studio_overrides), dict(m._studio_overrides.defaults)),
        origins=dict(m._studio_tracker.origins),
        document=session.document,
        projection=session.projection,
        file=(session.project_dir / "flowsheet.yaml").read_bytes(),
    )


def save_fluid_project(project_dir, method, component):
    """Write Feed -> Heater -> Product on a real Helmholtz package."""
    from idaes.models.properties.general_helmholtz import helmholtz_available

    if not helmholtz_available():
        pytest.skip("Helmholtz external functions unavailable")
    package = databank.validate_package(dict(method=method, components=[component]))
    assert package.ok, package.issues
    save_flowsheet_atomic(
        project_dir,
        FlowsheetDocument(
            property_packages={
                "thermo": dict(
                    type_id=package.type_id,
                    config=package.model_dump(mode="json")["config"],
                )
            },
            units={
                name: dict(
                    type_id=f"idaes.models.unit_models:{name}",
                    config={"property_package": {"$ref": "thermo"}},
                )
                for name in ("Feed", "Heater", "Product")
            },
            arcs={
                "S1": dict(source="Feed.outlet", destination="Heater.inlet"),
                "S2": dict(source="Heater.outlet", destination="Product.inlet"),
            },
            specs=[dict(op="scale_spec", target="Feed.flow_mol[0]", factor=0.1)],
        ),
    )


@pytest.mark.component
@pytest.mark.parametrize(
    "method, component, enthalpy",
    [
        ("iapws95", "water", 5000),
        ("helmholtz", "carbon_dioxide", 20000),
        ("helmholtz", "1_1_1_2_tetrafluoroethane", 40000),
    ],
)
def test_real_fluid_previews_are_reversible(
    studio_project_dir, method, component, enthalpy
):
    save_fluid_project(studio_project_dir, method, component)

    def feed(flow):
        return [
            dict(op="set_spec", target=f"Feed.{name}[0]", value=value)
            for name, value in [
                ("flow_mol", flow),
                ("pressure", 2e6),
                ("enth_mol", enthalpy),
            ]
        ]

    def preview_reject_commit(session, flow):
        start, rev = rollback_state(session), session.rev
        for _ in range(3):
            preview = call(
                session, "apply_patch", expected_rev=rev, ops=feed(flow), dry_run=True
            )
            assert preview.ok, preview
            assert rollback_state(session) == start
        missing = dict(op="set_spec", target="Feed.missing[0]", value=1)
        bad = call(session, "apply_patch", expected_rev=rev, ops=[*feed(flow), missing])
        assert not bad.ok and "'Feed.missing[0]'" in bad.error.message, bad
        assert rollback_state(session) == start
        # A bound taken from the property package still follows its Param.
        pressure = session.model.fs.Feed.pressure[0]
        limit = session.model.fs.thermo.pressure_max
        original = limit.value
        limit.set_value(original / 2)
        assert pressure.ub == pytest.approx(original / 2)
        limit.set_value(original)
        commit = call(session, "apply_patch", expected_rev=rev, ops=feed(flow))
        assert commit.ok, commit
        assert commit.result["dof_after"] == preview.result["dof_after"]
        fixed = session.model.fs.Feed.flow_mol[0]
        assert fixed.fixed and fixed.value == flow

    first = KernelSession(studio_project_dir)
    assert first.projection.dof == 4
    preview_reject_commit(first, 10)
    reopened = KernelSession(studio_project_dir)
    assert reopened.model.fs.Feed.flow_mol[0].value == 10
    assert reopened.projection.dof == 1
    preview_reject_commit(reopened, 12)


@pytest.mark.component
@pytest.mark.parametrize(
    "method, component",
    [("iapws95", "water"), ("helmholtz", "1_1_1_2_tetrafluoroethane")],
)
def test_committed_bounds_stay_editable(studio_project_dir, method, component):
    save_fluid_project(studio_project_dir, method, component)

    def edit(session, *ops, dry_run=False):
        response = call(
            session,
            "apply_patch",
            expected_rev=session.rev,
            ops=list(ops),
            dry_run=dry_run,
        )
        assert response.ok, response
        return response.result

    def limits(lb, ub):
        target = "Feed.pressure[0]"
        return dict(op="set_bounds", target=target, lb=lb, ub=ub, units="bar")

    def fix(name, value, units=None):
        target = f"Feed.{name}[0]"
        return dict(op="set_spec", target=target, value=value, units=units)

    session = KernelSession(studio_project_dir)
    pressure = session.model.fs.Feed.pressure[0]
    # The property package assigns a mutable Param and the domain is PositiveReals.
    package_bounds, domain, guess = pressure.bounds, pressure.domain, pressure.value
    edit(session, limits(1, 20), dry_run=True)
    edit(session, limits(1, 20))
    edit(session, limits(2, 10))
    assert pressure.bounds == pytest.approx((2e5, 1e6))
    assert not pressure.fixed and pressure.value == guess

    reopened = KernelSession(studio_project_dir)
    for session in (session, reopened):
        pressure = session.model.fs.Feed.pressure[0]
        assert pressure.bounds == pytest.approx((2e5, 1e6))
        start = rollback_state(session)
        edit(session, fix("flow_mol", 10), dry_run=True)
        assert rollback_state(session) == start
        missing = dict(op="set_spec", target="Feed.missing[0]", value=1)
        ops = [limits(3, 4), missing]
        assert not call(session, "apply_patch", expected_rev=session.rev, ops=ops).ok
        assert rollback_state(session) == start

    # A solve in another mode works on a clone, which must own its bounds too.
    clone = session.model.clone()
    apply_specs(clone, FlowsheetDocument())
    clone.fs.thermo.pressure_max.set_value(5e6)
    assert clone.fs.Feed.pressure[0].ub == pytest.approx(5e6)

    # Undo saves the earlier document and reloads it with the earlier values.
    before = session.document, call(session, "export_values").result
    preview = edit(session, fix("pressure", -5, "bar"), dry_run=True)
    commit = edit(session, fix("pressure", -5, "bar"))
    warning = (
        "fs.Feed.properties[0.0].pressure is fixed at -500000 Pa, "
        "below its lower limit of 200000 Pa."
    )
    assert warning in preview["warnings"]
    assert commit["warnings"] == preview["warnings"]
    save_flowsheet_atomic(studio_project_dir, before[0])
    session = KernelSession(studio_project_dir)
    assert call(session, "import_values", variables=before[1]).ok
    pressure = session.model.fs.Feed.pressure[0]
    assert pressure.bounds == pytest.approx((2e5, 1e6))
    assert not pressure.fixed and pressure.value == guess

    # Clearing the limits brings back the objects the package assigned.
    fs = session.model.fs
    edit(session, dict(op="remove_spec", target="Feed.pressure[0]"))
    assert pressure._lb is fs.thermo.pressure_min
    assert pressure._ub is fs.thermo.pressure_max
    assert pressure.domain is domain and pressure.bounds == package_bounds
    edit(session, fix("flow_mol", 10), dry_run=True)
    # Without limits the package and domain still apply.
    result = edit(session, fix("pressure", -5, "bar"), dry_run=True)
    assert "below its lower limit of" in result["warnings"][0]


@pytest.mark.component
@pytest.mark.parametrize(
    "ops, expected",
    [
        # Exactly at a limit, and 0.29 bar, which converts to 28.999999999999996 kPa.
        ([dict(op="set_spec", target="p", value=100)], None),
        ([dict(op="set_spec", target="p", value=0.29, units="bar")], None),
        # A provisional guess outside the limits.
        ([dict(op="set_spec", target="p", value=-5, fixed=False)], None),
        (
            [dict(op="set_spec", target="p", value=-5)],
            "fs.p is fixed at -5 kPa, below its lower limit of 29 kPa.",
        ),
        # Limits moved past a value that is already fixed, under either name.
        (
            [
                dict(op="set_spec", target="p", value=50),
                dict(op="set_bounds", target="fs.p", lb=None, ub=2e4, units="Pa"),
            ],
            "fs.p is fixed at 50 kPa, above its upper limit of 20 kPa.",
        ),
        # With no assigned limit left, the domain decides.
        (
            [
                dict(op="set_spec", target="p", value=-5),
                dict(op="set_bounds", target="p", lb=None, ub=None),
            ],
            "fs.p is fixed at -5 kPa, below its lower limit of 0 kPa.",
        ),
    ],
)
def test_fixed_value_outside_limits_warns(project, ops, expected):
    (project / "hooks.py").write_text(
        HOOKS + "    m.fs.p = pyo.Var(domain=pyo.PositiveReals, initialize=50,\n"
        "        bounds=(29, 100), units=pyo.units.kPa)\n"
    )
    session = KernelSession(project)
    results = [
        call(session, "apply_patch", expected_rev=0, ops=ops, dry_run=dry_run)
        for dry_run in (True, False)
    ]
    for result in results:
        assert result.ok, result
        limits = [w for w in result.result["warnings"] if " limit of " in w]
        assert limits == ([expected] if expected else [])
    value = session.model.fs.p.value
    # The override is kept, reopens, and warns until it is corrected.
    session = KernelSession(project)
    assert session.model.fs.p.value == value
    other = [dict(op="set_spec", target="y", value=4)]
    result = call(session, "apply_patch", expected_rev=0, ops=other, dry_run=True)
    assert (expected in result.result["warnings"]) if expected else result.ok


@pytest.mark.component
def test_value_outside_limits_does_not_block_reopening(project):
    # Like the HDA example, the hook fails while a value is outside its limits.
    (project / "hooks.py").write_text(
        HOOKS + "    m.fs.t = pyo.Var(initialize=800, bounds=(770, 835))\n"
        "def custom_scaling(m):\n"
        "    if not 770 <= m.fs.t.value <= 835:\n"
        "        raise ValueError('trivially infeasible')\n"
        "    m.fs.runs = pyo.Param(initialize=1)\n"
        "    m.fs.y.set_value(3)\n"
    )

    def patch(session, value, dry_run=False):
        ops = [dict(op="set_spec", target="t", value=value)]
        result = call(
            session, "apply_patch", expected_rev=session.rev, ops=ops, dry_run=dry_run
        )
        assert result.ok, result
        return [w for w in result.result["warnings"] if " limit of " in w]

    session = KernelSession(project)
    assert session.model.fs.component("runs") is not None
    warning = ["fs.t is fixed at 877.5, above its upper limit of 835."]
    assert patch(session, 877.5) == warning
    saved = (project / "flowsheet.yaml").read_bytes()

    session = KernelSession(project)
    fs = session.model.fs
    assert (fs.t.value, fs.t.fixed, fs.t.bounds) == (877.5, True, (770, 835))
    assert (project / "flowsheet.yaml").read_bytes() == saved
    assert fs.component("runs") is None
    # The held hook runs with the correction. A preview leaves no trace of it.
    assert patch(session, 900) == [warning[0].replace("877.5", "900")]
    assert patch(session, 810, dry_run=True) == []
    assert (fs.component("runs"), fs.y.value, fs.t.value) == (None, 2, 900)
    assert patch(session, 810) == []
    assert (fs.component("runs") is not None, fs.y.value) == (True, 3)
    fs.y.set_value(5)
    assert patch(session, 820) == []
    assert fs.y.value == 5
    assert KernelSession(project).model.fs.t.value == 820


@pytest.mark.component
def test_scaling_hook_error_within_limits_stops_opening(project):
    (project / "hooks.py").write_text(
        HOOKS + "def custom_scaling(m):\n    raise ValueError('broken hook')\n"
    )
    with pytest.raises(ValueError, match="broken hook"):
        KernelSession(project)


@pytest.mark.integration
def test_cancel_background_initialization(project):
    if not shutil.which("ipopt"):
        pytest.skip("Requires IPOPT")
    from queue import Queue

    (project / "hooks.py").write_text(
        HOOKS + "\ndef custom_init(m):\n"
        "    import time\n"
        "    m.fs.y.fix(77)\n"
        "    m.fs.scratch = pyo.Suffix()\n"
        "    time.sleep(0.25)\n"
    )
    events = Queue()
    session = KernelSession(project, on_event=events.put)
    before = session.model
    result = call(session, "initialize", wait=False, strategy="hook", job_id="init")
    assert result.result == dict(job_id="init", status="running")
    assert events.get(timeout=5).event == "progress"
    assert call(session, "cancel_job", job_id="init").result["cancelled"]
    session.close()
    assert session.model is before and not before.fs.y.fixed and before.fs.y.value == 2
    assert before.fs.component("scratch") is None and session.state_seq == 0
    assert session.snapshots.load_run("init").status == "cancelled"


@pytest.mark.component
def test_decision_ops_normalize_fs_prefix(project):
    session = KernelSession(project)
    added = call(
        session,
        "apply_patch",
        expected_rev=0,
        ops=[dict(op="add_decision", target="y")],
    )
    assert added.ok
    dup = call(
        session,
        "apply_patch",
        expected_rev=1,
        ops=[dict(op="add_decision", target="fs.y")],
    )
    assert not dup.ok and dup.error.code == "VALIDATION_ERROR"
    removed = call(
        session,
        "apply_patch",
        expected_rev=1,
        ops=[dict(op="remove_decision", target="fs.y")],
    )
    assert removed.ok and session.document.optimization.decisions == []


@pytest.mark.component
def test_oversized_event_does_not_drop_ipc_client(project):
    from idaes_studio.contracts.kernel_msgs import KernelEvent, MAX_FRAME_BYTES
    from idaes_studio.kernel import KernelClient

    with KernelClient(project, allow_exec=True) as client:
        # Trigger a live worker request emitting an oversized event via session callback
        # by verifying the worker stays alive after emitting an oversized event.
        oversized = (
            "from idaes_studio.contracts.kernel_msgs import KernelEvent, MAX_FRAME_BYTES\n"
            "import gc\n"
            "from idaes_studio.kernel.session import KernelSession\n"
            "sess = next(o for o in gc.get_objects() if isinstance(o, KernelSession))\n"
            "sess._on_event(KernelEvent(type='event', event='job_finished', request_id='bg', payload={'blob': 'x' * (MAX_FRAME_BYTES + 1024)}))\n"
        )
        res = client.request(
            "exec_kernel_python", dict(code=oversized, commit_mode="rollback")
        )
        assert res.ok
        ev = client.events.get(timeout=5)
        assert isinstance(ev, KernelEvent) and ev.payload.get("truncated") is True
        # Client must remain alive and responsive to subsequent requests
        status = client.request("status")
        assert status.ok


@pytest.mark.component
def test_remove_spec_and_scale_spec_refresh_equation_projection(studio_project_dir):
    (studio_project_dir / "hooks.py").write_text(
        "import pyomo.environ as pyo\n"
        "def post_build(m):\n"
        "    m.fs.x = pyo.Var(initialize=4)\n"
        "    m.fs.x.fix(4)\n"
        "    m.fs.y = pyo.Var(initialize=2)\n"
        "def custom_constraints(m):\n"
        "    m.fs.balance = pyo.Constraint(expr=m.fs.x == m.fs.y**2)\n"
    )
    save_flowsheet_atomic(studio_project_dir, FlowsheetDocument())
    session = KernelSession(studio_project_dir)
    assert call(
        session,
        "apply_patch",
        expected_rev=0,
        ops=[dict(op="set_spec", target="x", value=9)],
    ).ok
    assert session.projection.equations[0].residual == pytest.approx(5.0)
    assert call(
        session,
        "apply_patch",
        expected_rev=1,
        ops=[dict(op="remove_spec", target="x")],
    ).ok
    assert session.projection.equations[0].residual == pytest.approx(0.0)
    assert call(
        session,
        "apply_patch",
        expected_rev=2,
        ops=[dict(op="scale_spec", target="balance", factor=0.25)],
    ).ok
    assert session.projection.equations[0].scaling_factor == pytest.approx(0.25)
