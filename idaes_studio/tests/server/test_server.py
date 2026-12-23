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
from idaes_studio.server import create_app, get_token
from idaes_studio.server.security import read_token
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
    events = []
    while True:
        event = TypeAdapter(WsEvent).validate_python(ws.receive_json())
        events.append(event)
        if event.type == kind:
            return events
        assert event.type not in ("heartbeat", "solve_finished"), events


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
        assert until(ws, "solve_finished")[-1].status == "cancelled"
        assert client.get("/api/model").json() == before
        assert (
            post(client, "inspect", target="variables", limit=1)["projection"][
                "variables"
            ][0]["value"]
            == -1.2
        )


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
