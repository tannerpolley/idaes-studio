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
"""Control plane regressions against real kernel subprocesses."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import json
import os
import shutil
import sys
from threading import Barrier
from time import monotonic, sleep
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import TypeAdapter
from starlette.testclient import WebSocketDenialResponse

from idaes_studio.contracts import ModelProjection, WsEvent
from idaes_studio.contracts.mcp_io import SolveRunRecord
from idaes_studio.server import create_app, get_token
from idaes_studio.server.security import read_token
from idaes_studio.server.service import _solve_facts
from idaes_studio.server.ws import EventHub
from idaes_studio.workspace import (
    FlowsheetDocument,
    init_project,
    save_flowsheet_atomic,
)

HOOKS = """import pyomo.environ as pyo
def post_build(m):
    m.fs.x = pyo.Var(initialize=4)
    m.fs.y = pyo.Var(initialize=2)
def custom_constraints(m):
    m.fs.balance = pyo.Constraint(expr=m.fs.x == m.fs.y**2)
def custom_init(m):
    m.fs.y.set_value(3)
"""
PATCH = dict(expected_rev=0, ops=[dict(op="set_spec", target="x", value=8)])
URL = "http://127.0.0.1:8910"


@pytest.fixture
def project(studio_project_dir):
    init_project(studio_project_dir)
    (studio_project_dir / "hooks.py").write_text(HOOKS)
    save_flowsheet_atomic(
        studio_project_dir, FlowsheetDocument(specs=[dict(target="x", value=4)])
    )
    return studio_project_dir


def client_for(project, **kwargs):
    app = create_app(
        project, port=8910, enable_watcher=kwargs.pop("enable_watcher", False), **kwargs
    )
    return TestClient(
        app, base_url=URL, headers={"Authorization": "Bearer " + get_token(project)}
    )


def post(client, path, **fields):
    response = client.post("/api/" + path, json=fields)
    assert response.status_code == 200, response.text
    return response.json()


def until(ws, kind):
    # Heartbeats may already be queued while the synchronous POST runs.
    deadline = monotonic() + 15
    events = []
    while True:
        event = TypeAdapter(WsEvent).validate_python(ws.receive_json())
        events.append(event)
        if event.type == kind:
            return events
        assert event.type != "solve_finished", events
        assert monotonic() < deadline, (kind, events)


@pytest.mark.unit
def test_wait_keeps_heartbeats_queued_during_a_solve():
    hub = EventHub()
    hub.emit("heartbeat")
    hub.emit("solve_finished", job_id="job", status="converged")
    queued = iter(hub.history)
    ws = SimpleNamespace(receive_json=lambda: next(queued).model_dump(mode="json"))
    assert until(ws, "solve_finished") == list(hub.history)


@pytest.mark.component
def test_security_and_discovery(project, monkeypatch, tmp_path):
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("Studio SPA")
    (static / "assets" / "index.js").write_text("studio()")
    monkeypatch.setattr("idaes_studio.server.app._STATIC", static)
    app = create_app(project, port=8910, enable_watcher=False)
    runtime = project / ".idaes-studio"
    token = get_token(project)
    assert read_token(project) == token and len(token) >= 43
    assert (runtime / "token").stat().st_mode & 0o777 == 0o600
    discovery = runtime / "server.json"
    with TestClient(app, base_url=URL) as client:
        assert client.get("/").text == client.get("/project").text == "Studio SPA"
        assert client.get("/assets/index.js").text == "studio()"
        info = json.loads(discovery.read_text())
        assert set(info) == {"pid", "port", "url", "mcp_url", "version"}
        assert token not in discovery.read_text()
        assert info["pid"] == os.getpid() and info["port"] == 8910
        assert info["url"] == URL and info["mcp_url"] == URL + "/mcp"
        for path in ["/api/model", "/api/model?token=" + token, "/mcp", "/mcp/"]:
            assert client.get(path).status_code == 401
        assert (
            client.get(
                "/api/model", headers={"Authorization": "Bearer bad"}
            ).status_code
            == 401
        )
        for headers, code in [
            ({}, 401),
            ({"Origin": URL + ".bad"}, 403),
            ({"Host": "testserver"}, 421),
            ({"Host": "localhost:8911"}, 421),
        ]:
            assert client.get("/api/model", headers=headers).status_code == code
            with pytest.raises(WebSocketDenialResponse) as denied:
                with client.websocket_connect(
                    "ws://127.0.0.1:8910/ws", headers=headers
                ):
                    pytest.fail("WebSocket accepted")
            assert denied.value.status_code == code
        auth = {"Authorization": "Bearer " + token, "Origin": "http://localhost:8910"}
        assert client.get("/api/status", headers=auth).status_code == 200
        with client.websocket_connect(
            "ws://127.0.0.1:8910/ws?token=" + token, headers={"Origin": URL}
        ):
            pass
    assert not discovery.exists() and get_token(project) == token
    with pytest.raises(ValueError):
        create_app(project, host="0.0.0.0")


@pytest.mark.component
def test_single_writer_undo_and_mcp(project):
    with client_for(project) as client:
        barrier = Barrier(2)

        def patch():
            barrier.wait(timeout=5)
            return client.post("/api/patch", json=PATCH)

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: patch(), range(2)))
        committed, conflict = sorted(responses, key=lambda r: r.status_code)
        assert committed.status_code == 200 and committed.json()["rev"] == 1
        assert (
            conflict.status_code == 409
            and conflict.json()["error"]["code"] == "REV_CONFLICT"
        )
        service = client.app.state.service

        async def agent_patch():
            return await service.call_tool(
                "apply_flowsheet_patch", PATCH, actor="MCP:fixture"
            )

        assert client.portal.call(agent_patch)["error"]["code"] == "REV_CONFLICT"
        assert post(client, "undo")["rev"] == 2
        model = client.get("/api/model").json()
        assert model["variables"][0]["value"] == 4
        assert (
            post(client, "patch", **dict(PATCH, expected_rev=2, dry_run=True))["rev"]
            == 2
        )
        assert client.get("/api/model").json() == model


@pytest.mark.component
def test_files_snapshots_and_frontend(project):
    (project / "outside").symlink_to(project.parent)
    with client_for(project) as client:
        files = client.get("/api/files").json()["files"]
        assert "hooks.py" in files and "flowsheet.yaml" in files
        assert not any(".idaes-studio" in f for f in files)
        for path in (
            "../secret",
            "outside/secret",
            ".idaes-studio/token",
            str(project / "hooks.py"),
        ):
            assert client.get("/api/files", params={"path": path}).status_code == 422
        assert (
            client.get("/api/files?path=flowsheet.yaml").json()["content"]
            == (project / "flowsheet.yaml").read_text()
        )
        model = ModelProjection.model_validate(client.get("/api/model").json())
        assert set(model.topology["optimization"]) == {
            "objective",
            "decisions",
            "inequalities",
            "studies",
        }
        assert post(client, "inspect", target="variables", limit=1)["total"] == 2
        assert post(client, "diagnostics", checks=["dm"])["report"]["dof"] == 0
        assert (
            post(client, "catalog", query="Heater", limit=1)["entries"]
            == client.get("/api/catalog?query=Heater&limit=1").json()["entries"]
        )
        assert client.post("/api/exec", json={"code": "result=1"}).status_code == 403
        assert post(client, "export")["path"] == str(project / "export_flowsheet.py")
        name = post(client, "snapshots", action="save")["snapshots"][0]["name"]
        assert client.get("/api/snapshots").json()["snapshots"][0]["actor"] == "human"
        post(client, "patch", **PATCH)
        live = client.get("/api/model").json()
        preview = client.get(f"/api/snapshots/{name}/model")
        assert preview.status_code == 200, preview.text
        assert (
            ModelProjection.model_validate(preview.json()).variables == model.variables
        )
        assert live["variables"][0]["value"] == 8
        assert client.get("/api/model").json() == live
        assert client.delete("/api/snapshots", params={"name": name}).status_code == 200
        assert client.get("/api/snapshots").json()["snapshots"] == []


@pytest.mark.component
def test_property_check_keeps_other_findings(project):
    save_flowsheet_atomic(project, FlowsheetDocument())
    with client_for(project) as client:
        before = post(client, "diagnostics", checks=["structural"])["report"]
        assert before["dof"] == 1 and before["dm"]["underconstrained"]
        assert before["warnings"]
        for _ in range(2):
            after = post(client, "diagnostics", checks=["property_reference"])["report"]
            assert after["warnings"][:-1] == before["warnings"]
            assert after["warnings"][-1]["message"].startswith("No equipment uses")
            assert {**after, "warnings": []} == {**before, "warnings": []}
            assert client.get("/api/diagnostics").json()["report"] == after
        # Findings of an earlier revision do not return.
        post(client, "patch", **PATCH)
        after = post(client, "diagnostics", checks=["property_reference"])["report"]
        assert after["dof"] == 0 and not after["dm"]["underconstrained"]
        assert [w["code"] for w in after["warnings"]] == ["property_reference"]


@pytest.mark.integration
def test_solve_ws_and_reload(project):
    if not shutil.which("ipopt"):
        pytest.skip("Requires IPOPT")
    with client_for(project) as client, client.websocket_connect(
        "ws://127.0.0.1:8910/ws"
    ) as ws:
        post(
            client,
            "patch",
            expected_rev=0,
            ops=[dict(op="add_unit", name="H", type_id="idaes.core:UnitModelBlock")],
        )
        events = until(ws, "topology_changed")
        assert post(client, "initialize", strategy="hook")["status"] == "converged"
        events += until(ws, "solve_finished")
        output = post(client, "solve", pipeline="direct")
        assert output["status"] == "converged", output
        events += until(ws, "solve_finished")
        assert events[-1].status == "converged"
        assert any(
            e.type == "solve_started" and e.job_id == output["job_id"] for e in events
        )
        assert any(
            e.type == "solve_iteration" and e.job_id == output["job_id"] for e in events
        )
        assert post(client, "reload")["loaded"] == ["fs.y"]
        events += until(ws, "workspace_reloaded")
        assert [e.seq for e in events] == list(range(1, len(events) + 1))


@pytest.mark.integration
def test_finish_event_reports_the_true_outcome(project):
    if not shutil.which("ipopt"):
        pytest.skip("Requires IPOPT")
    # x is fixed, so y must solve x == y**2, which has no real root for x < 0.
    with client_for(project) as client, client.websocket_connect(
        "ws://127.0.0.1:8910/ws"
    ) as ws:

        def solve(**fields):
            run = post(client, "solve", **fields)["run"]
            event = until(ws, "solve_finished")[-1]
            assert (event.job_id, event.status) == (run["job_id"], run["status"])
            assert event.kind == "solve"
            assert (
                client.get("/api/status").json()["last_finished"]
                == event.model_dump(mode="json")
            )
            return run, event

        def described(run, event):
            assert run["termination_condition"] and run["iterations"] is not None
            assert event.termination_condition == run["termination_condition"]
            assert event.iterations == run["iterations"]
            assert event.primal_infeasibility == run["max_residual"]

        def values():
            return [v["value"] for v in client.get("/api/model").json()["variables"]]

        def edit(*ops):
            rev = client.get("/api/status").json()["rev"]
            post(client, "patch", expected_rev=rev, ops=list(ops))

        assert client.get("/api/status").json()["last_finished"] is None
        run, event = solve(pipeline="direct")
        assert event.status == "converged" and not event.iterate_recovered
        described(run, event)

        edit(dict(op="set_spec", target="x", value=-4))
        status = client.get("/api/status").json()
        assert status["last_finished"]["job_id"] == event.job_id
        assert status["last_finished"]["rev"] < status["rev"]

        before = values()
        run, event = solve(pipeline="direct")
        assert event.status in ("failed", "infeasible")
        assert not event.iterate_recovered and values() == before
        described(run, event)

        run, event = solve(
            pipeline="guided", options={"studio_recovery": {"stages": ["solve"]}}
        )
        assert event.status in ("failed", "infeasible")
        assert event.iterate_recovered and values() == before
        described(run, event)

        # Not square: stops in the precheck, before any flowsheet solve.
        edit(dict(op="unfix_spec", target="x"))
        _, event = solve(pipeline="direct")
        assert event.status == "failed" and event.error
        assert event.termination_condition is None
        assert event.iterations is None and event.primal_infeasibility is None

        edit(dict(op="set_spec", target="x", value=9))
        run, event = solve(pipeline="direct")
        assert event.status == "converged" and event.error is None
        described(run, event)

        # A second IPOPT call polishes the result, so no single count is the run's.
        guided = dict(pipeline="guided")
        run, event = solve(
            **guided, options={"studio_recovery": {"stages": ["solve"]}}
        )
        assert event.status == "converged" and event.kind == "solve"
        assert run["stages"].count("primary") == 2 and event.iterations is None
        assert event.primal_infeasibility == run["max_residual"]

        # Preparation alone is not a solution of the edited model.
        edit(dict(op="set_spec", target="x", value=16))
        post(
            client,
            "solve",
            **guided,
            options={"studio_recovery": {"stages": ["unit_initialize"]}},
        )
        event = until(ws, "solve_finished")[-1]
        assert event.status == "converged" and event.kind == "initialize"

        # A real timeout, before the solver can finish.
        run = post(client, "solve", pipeline="direct", timeout_s=0.001)["run"]
        event = until(ws, "solve_finished")[-1]
        assert event.status == run["status"] == "timeout"
        assert event.primal_infeasibility is None and not event.iterate_recovered

        # New values at the same revision: the outcome is no longer current.
        name = post(client, "snapshots", action="save")["snapshots"][0]["name"]
        post(client, "snapshots", action="restore", name=name)
        status = client.get("/api/status").json()
        assert status["rev"] == event.rev and status["last_finished"] is None

        post(client, "initialize", strategy="hook")
        event = until(ws, "solve_finished")[-1]
        assert event.kind == "initialize" and event.iterations is None


@pytest.mark.integration
def test_stopped_runs_report_where_the_restored_values_were_solved(project):
    if not shutil.which("ipopt"):
        pytest.skip("Requires IPOPT")
    with client_for(project, allow_exec=True) as client:

        def status():
            return client.get("/api/status").json()

        def values():
            return [v["value"] for v in client.get("/api/model").json()["variables"]]

        def edit(x):
            op = dict(op="set_spec", target="x", value=x)
            post(client, "patch", expected_rev=status()["rev"], ops=[op])

        def finish(expected, **fields):
            output = post(client, "solve", pipeline="direct", **fields)
            event = status()["last_finished"]
            assert event["job_id"] == output["job_id"]
            assert event["status"] == expected
            return event["results_rev"]

        def stopped():
            before = values()
            results_rev = finish("timeout", timeout_s=0.001)
            assert values() == before
            return results_rev

        def solved():
            results_rev = finish("converged")
            assert results_rev == status()["rev"]
            return results_rev

        assert stopped() is None  # never solved
        first, at_first = solved(), values()
        assert stopped() == first == status()["rev"]
        edit(9)
        assert stopped() == stopped() == first < status()["rev"]
        second, at_second = solved(), values()
        assert stopped() == second

        # Undo and redo bring back values together with where they were solved.
        for action, results_rev, expected in [
            ("undo", first, at_first),
            ("redo", second, at_second),
        ]:
            post(client, action)
            assert values() == expected and stopped() == results_rev < status()["rev"]

        # A failed run leaves no known solution, until an undo restores one.
        edit(-4)
        assert finish("infeasible") is None and stopped() is None
        post(client, "undo")
        assert values() == at_second and stopped() == second

        # A reload transfers the values, unless asked not to.
        post(client, "reload")
        assert values() == at_second and stopped() == second
        post(client, "reload", preserve_values=False)
        assert status()["last_finished"] is None and stopped() is None

        # Replaced at the same revision by values of unknown origin.
        solved()
        name = post(client, "snapshots", action="save")["snapshots"][0]["name"]
        edit(16)
        post(client, "snapshots", action="restore", name=name)
        assert stopped() is None
        solved()
        post(client, "exec", code="fs.y.set_value(11)", commit_mode="keep")
        assert stopped() is None

        # Undoing to values from before the first solve is not a solved state.
        post(client, "reload", preserve_values=False)
        edit(25)
        solved()
        post(client, "undo")
        assert stopped() is None


@pytest.mark.unit
def test_finish_event_omits_facts_that_do_not_describe_the_solve():
    run = SolveRunRecord(
        job_id="j",
        rev=1,
        state_seq=1,
        struct_hash="x",
        actor="human",
        mode="simulate",
        status="cancelled",
        started_at="2026-01-01T00:00:00Z",
        finished_at="2026-01-01T00:00:01Z",
        stages=["precheck", "initialize"],
        termination_condition="cancelled",
        iterations=7,
        max_residual=0.5,
        iterate_recovered=True,
    )
    # The rows came from an initialization subproblem.
    facts = _solve_facts(run)
    assert facts["iterations"] is None and facts["primal_infeasibility"] is None
    assert not facts["iterate_recovered"]
    # A later converged run may still carry the flag of a failed earlier attempt.
    solved = dict(status="converged", stages=["precheck", "primary"])
    facts = _solve_facts(run.model_copy(update=solved))
    assert facts["iterations"] == 7 and not facts["iterate_recovered"]


@pytest.mark.unit
def test_finish_event_keeps_the_termination_that_an_error_explains():
    run = SolveRunRecord(
        job_id="j",
        rev=1,
        state_seq=1,
        struct_hash="x",
        actor="human",
        mode="simulate",
        status="failed",
        started_at="2026-01-01T00:00:00Z",
        finished_at="2026-01-01T00:00:01Z",
        stages=["precheck", "scaling", "primary"],
        termination_condition="propertyEvaluationError",
        iterations=7,
        max_residual=1e-12,
        error=dict(code="SOLVE_FAILED", message="No heat capacity at 1050 K."),
    )
    assert _solve_facts(run) == dict(
        termination_condition="propertyEvaluationError",
        iterations=7,
        primal_infeasibility=1e-12,
        iterate_recovered=False,
    )


@pytest.mark.integration
def test_live_cancel_and_cached_reads(project, monkeypatch):
    if not shutil.which("ipopt"):
        pytest.skip("Requires IPOPT")
    (project / "hooks.py").write_text("""import pyomo.environ as pyo
def post_build(m):
    m.fs.x = pyo.Var(range(3000), initialize=-1.2)
def objective(m):
    x = m.fs.x
    return sum(100*(x[i+1]-x[i]**2)**2+(1-x[i])**2 for i in range(2999))
""")
    save_flowsheet_atomic(project, FlowsheetDocument(mode="optimize"))
    with client_for(project) as client, client.websocket_connect(
        "ws://127.0.0.1:8910/ws"
    ) as ws:
        before = client.get("/api/model").json()
        job = post(client, "solve", pipeline="direct", wait=False)
        assert job["status"] == "running"
        until(ws, "solve_iteration")
        with monkeypatch.context() as patch:

            def forbidden(*args, **kwargs):
                pytest.fail("Unexpected kernel IPC while solving")

            patch.setattr(
                client.app.state.service.supervisor.client, "submit", forbidden
            )
            conflict = client.post("/api/patch", json=PATCH)
            assert (
                conflict.status_code == 409
                and conflict.json()["error"]["code"] == "JOB_RUNNING"
            )
            for path in ("status", "model", "diagnostics"):
                assert client.get("/api/" + path).json()["stale_while_running"]
        cancel = post(client, "cancel", job_id=job["job_id"])
        assert cancel["cancelled"] and not cancel["iterate_recovered"]
        event = until(ws, "solve_finished")[-1]
        assert event.status == event.termination_condition == "cancelled"
        assert event.iterations is not None and event.primal_infeasibility is None
        assert not event.iterate_recovered and event.results_rev is None
        assert client.get("/api/model").json() == before
        assert (
            post(client, "inspect", target="variables", limit=1)["projection"][
                "variables"
            ][0]["value"]
            == -1.2
        )


@pytest.mark.integration
def test_cancelled_solve_reports_where_the_restored_values_were_solved(project):
    if not shutil.which("ipopt"):
        pytest.skip("Requires IPOPT")
    # Starts at the optimum for a=1. a=-3 takes IPOPT seconds.
    (project / "hooks.py").write_text("""import pyomo.environ as pyo
def post_build(m):
    m.fs.a = pyo.Var(initialize=1)
    m.fs.x = pyo.Var(range(3000), initialize=1)
def objective(m):
    x = m.fs.x
    return sum(100*(x[i+1]-x[i]**2)**2+(m.fs.a-x[i])**2 for i in range(2999))
""")
    spec = dict(op="set_spec", target="a", value=-3)
    save_flowsheet_atomic(
        project,
        FlowsheetDocument(mode="optimize", specs=[dict(target="a", value=1)]),
    )
    with client_for(project) as client, client.websocket_connect(
        "ws://127.0.0.1:8910/ws"
    ) as ws:

        def cancelled():
            job = post(client, "solve", pipeline="direct", wait=False)
            until(ws, "solve_iteration")
            assert post(client, "cancel", job_id=job["job_id"])["cancelled"]
            event = until(ws, "solve_finished")[-1]
            assert event.status == "cancelled"
            return event.results_rev

        output = post(client, "solve", pipeline="direct")
        assert output["status"] == "converged", output
        assert until(ws, "solve_finished")[-1].results_rev == 0
        post(client, "patch", expected_rev=0, ops=[spec])
        before = client.get("/api/model").json()
        assert cancelled() == cancelled() == 0
        assert client.get("/api/model").json() == before


@pytest.mark.integration
def test_watcher_success_and_failed_candidate(project):
    with client_for(project, enable_watcher=True, allow_exec=True) as client:
        first = client.get("/api/status").json()
        post(client, "exec", code="fs.y.set_value(11)", commit_mode="keep")

        def watch_edit(path, source):
            seq = client.get("/api/status").json()["seq"]
            path.write_text(source)
            deadline = monotonic() + 15
            while monotonic() < deadline:
                for event in client.get("/api/activity").json():
                    if event["actor"] == "watcher" and event["seq"] > seq:
                        return event
                sleep(0.05)
            pytest.fail(f"No reload for {path}")

        source = project / "custom" / "example.py"
        event = watch_edit(source, "VERSION = 1\n")
        assert event["diff_summary"]["generation"] == first["generation"] + 1
        second = client.get("/api/status").json()
        assert second["pid"] != first["pid"]
        assert client.get("/api/model").json()["variables"][1]["value"] == 11
        for path, code in [
            (project / "hooks.py", "def invalid(:\n"),
            (source, "invalid!\n"),
        ]:
            event = watch_edit(path, code)
            assert event["diff_summary"]["error"]["code"] == "BUILD_ERROR"
            current = client.get("/api/status").json()
            assert current["pid"] == second["pid"] and current["alive"]
            assert (
                post(client, "inspect", target="variables")["projection"]["variables"][
                    1
                ]["value"]
                == 11
            )


@pytest.mark.component
def test_event_batching_replay_and_gap():
    async def exercise():
        hub = EventHub(capacity=3)
        for i in range(100):
            hub.iterations("job", "human", [dict(iter=i, obj=2, inf_pr=1, inf_du=0)])
        await hub.finish_iterations()
        first, last = hub.history
        assert (last.timestamp - first.timestamp).total_seconds() >= 0.099
        assert [r.iter for event in hub.history for r in event.iterations] == list(
            range(100)
        )
        with hub.subscribe(since=1) as queue:
            assert queue.get_nowait().seq == 2
        hub.emit("heartbeat")
        hub.emit("heartbeat")
        with hub.subscribe(since=0) as queue:
            assert queue.get_nowait().type == "resync_required"

    asyncio.run(exercise())


@pytest.mark.component
def test_s7_mount_and_lifespans(project, monkeypatch):
    fastmcp = pytest.importorskip("fastmcp")
    seen = []

    @asynccontextmanager
    async def extra(app):
        seen.append(app.state.service.supervisor.pid)
        yield
        seen.append("closed")

    def router(service):
        routes = APIRouter()

        @routes.post("/api/chat")
        async def chat():
            return {"pid": service.supervisor.pid}

        return routes

    monkeypatch.setitem(
        sys.modules,
        "idaes_studio.mcp",
        SimpleNamespace(create_mcp=lambda service: fastmcp.FastMCP("Studio")),
    )
    monkeypatch.setitem(
        sys.modules, "idaes_studio.chat", SimpleNamespace(create_router=router)
    )
    with client_for(project, extra_lifespans=[extra]) as client:
        assert post(client, "chat")["pid"] == seen[0]
        response = client.post(
            "/mcp",
            follow_redirects=False,
            headers={"Accept": "application/json, text/event-stream"},
            json={
                "jsonrpc": "2.0",
                "method": "initialize",
                "id": 1,
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "studio-test", "version": "1"},
                },
            },
        )
        assert (
            response.status_code == 200 and "serverInfo" in response.text
        ), response.text
    assert seen[-1] == "closed"


@pytest.mark.integration
def test_pareto_preview_and_agent_attribution(project):
    if not shutil.which("ipopt"):
        pytest.skip("Requires IPOPT")
    (project / "hooks.py").write_text("""import pyomo.environ as pyo
def post_build(m):
    m.fs.x = pyo.Var(initialize=0.5, bounds=(0,2))
    m.fs.limit = pyo.Param(initialize=0.5, mutable=True)
    m.fs.minimum = pyo.Constraint(expr=m.fs.x >= m.fs.limit)
def objective(m):
    return m.fs.x**2
""")
    sweep = dict(parameter="fs.limit", epsilons=[1, 1.5], values=["fs.x"])
    save_flowsheet_atomic(
        project, FlowsheetDocument(mode="optimize", optimization={"studies": [sweep]})
    )
    with client_for(project) as client:
        service = client.app.state.service

        async def run():
            return await service.call_tool(
                "solve_flowsheet",
                {"pipeline": "direct", "sweep": sweep},
                actor="MCP:fixture",
            )

        output = client.portal.call(run)
        assert output["status"] == "converged", output
        assert output["run"]["actor"] == "MCP:fixture"
        first, last = output["run"]["pareto"]
        assert first["snapshot"] != last["snapshot"]
        before = client.get("/api/model").json()
        assert before["topology"]["optimization"]["studies"] == [sweep]
        assert before["variables"][0]["value"] == pytest.approx(1.5)
        preview = client.get("/api/snapshots/" + first["snapshot"] + "/model").json()
        assert preview["variables"][0]["value"] == pytest.approx(1)
        assert client.get("/api/model").json() == before
        assert client.get("/api/activity").json()[-1]["actor"] == "MCP:fixture"


@pytest.mark.unit
def test_watcher_source_ignores_project_root_and_external_paths(tmp_path):
    from types import SimpleNamespace
    from idaes_studio.server.watcher import WorkspaceWatcher

    watcher = WorkspaceWatcher(SimpleNamespace(project_dir=tmp_path))
    assert not watcher._source(2, str(tmp_path))
    assert not watcher._source(2, str(tmp_path.parent))
    assert watcher._source(2, str(tmp_path / "hooks.py"))
    assert watcher._source(2, str(tmp_path / "custom" / "membrane.py"))
    assert not watcher._source(2, str(tmp_path / "custom" / "__pycache__" / "m.py"))
