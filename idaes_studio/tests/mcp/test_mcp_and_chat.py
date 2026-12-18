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
"""Regression tests using the mounted server, real MCP transports and a test LLM."""

import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import signal
import socket
import sys
from time import monotonic

import pytest

pytest.importorskip("fastmcp")
pytest.importorskip("fastapi")
import tomllib

from click.testing import CliRunner
from fastmcp import Client, Context
from fastmcp.client.transports import StdioTransport, StreamableHttpTransport
import httpx
from mcp_types import Implementation
from pydantic import TypeAdapter
import uvicorn

from idaes_studio.chat import providers
from idaes_studio.cli import main
from idaes_studio.contracts.mcp_io import ChatEvent, TOOL_MODELS, tool_input_schema
from idaes_studio.mcp.stdio_bridge import discover
from idaes_studio.mcp.tools_costing import COSTING_TOOLS
from idaes_studio.mcp.tools_databank import DATABANK_TOOLS
from idaes_studio.mcp.tools_dynamics import DYNAMICS_TOOLS
from idaes_studio.server import create_app, get_token
from idaes_studio.server.security import StudioGuard
from idaes_studio.workspace import (
    FlowsheetDocument,
    init_project,
    save_flowsheet_atomic,
)

PATCH = dict(expected_rev=0, ops=[dict(op="set_spec", target="x", value=9)])
RECOVERY_TOOLS = {
    "recovery_run",
    "recovery_report",
    "convergence_advice",
    "apply_remediation",
    "rollback_remediation",
}
TOOLS = {
    *RECOVERY_TOOLS,
    *COSTING_TOOLS,
    *DYNAMICS_TOOLS,
    "catalog_search",
    "apply_flowsheet_patch",
    "inspect_model",
    "run_diagnostics",
    "initialize_flowsheet",
    "solve_flowsheet",
    "cancel_job",
    "snapshot_manage",
    "reload_workspace",
    "export_python",
    "exec_kernel_python",
}
EXPECTED_TOOLS = TOOLS | DATABANK_TOOLS | {"distillation"}
RESOURCES = {
    "idaes://workspace/manifest",
    "idaes://flowsheet/topology",
    "idaes://flowsheet/status",
    "idaes://flowsheet/streams",
    "idaes://flowsheet/diagnostics",
    "idaes://flowsheet/solve/latest",
}


@pytest.fixture
def project(studio_project_dir):
    init_project(studio_project_dir)
    (studio_project_dir / "hooks.py").write_text("""import pyomo.environ as pyo
def post_build(m):
    m.fs.x = pyo.Var(initialize=4)
    m.fs.y = pyo.Var(initialize=2)
def custom_constraints(m):
    m.fs.balance = pyo.Constraint(expr=m.fs.x == m.fs.y**2)
def custom_init(m):
    # Keep the real pipeline in this stage across at least one sample.
    import time
    time.sleep(0.8)
""")
    save_flowsheet_atomic(
        studio_project_dir,
        FlowsheetDocument(
            specs=[dict(target="x", value=4)], initialization={"strategy": "hook"}
        ),
    )
    return studio_project_dir


def _headers(project):
    return {"Authorization": "Bearer " + get_token(project)}


def _client(url, project):
    return Client(
        StreamableHttpTransport(url, headers=_headers(project)),
        client_info=Implementation(name="test-editor", version="1"),
    )


@asynccontextmanager
async def _live(project):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        app = create_app(project, port=port, enable_watcher=False)
        server = uvicorn.Server(
            uvicorn.Config(app, lifespan="on", log_level="warning", access_log=False)
        )
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(30):
                while not server.started:
                    if task.done():
                        await task
                        pytest.fail("Studio exited at startup")
                    await asyncio.sleep(0.05)
            async with httpx.AsyncClient(
                base_url=f"http://127.0.0.1:{port}",
                headers=_headers(project),
                timeout=30,
            ) as api:
                yield app, api
        finally:
            server.should_exit = True
            await task


@pytest.mark.integration
def test_mounted_contracts_and_solve(project, monkeypatch):
    sent = []
    report = Context.report_progress

    async def observe(ctx, *args, **kwargs):
        sent.append(monotonic())
        await report(ctx, *args, **kwargs)

    monkeypatch.setattr(Context, "report_progress", observe)

    async def exercise():
        async with _live(project) as (app, api), _client(
            app.state.server_info["mcp_url"], project
        ) as client:
            tools = await client.list_tools()
            assert {t.name for t in tools} == EXPECTED_TOOLS
            assert len([t for t in tools if t.name in COSTING_TOOLS and "properties" in t.input_schema]) == 5
            assert TOOLS - RECOVERY_TOOLS - COSTING_TOOLS - DYNAMICS_TOOLS == TOOL_MODELS.keys()
            trial = {"rev", "state_seq", "snapshot", "dynamic"}
            required = {"rev", "state_seq"}
            schemas = {
                "dynamics_config": (set(), set()),
                "dynamics_seed": (trial, required),
                "dynamics_run": (trial | {"wait"}, required),
                "dynamics_step_test": (trial | {"wait", "step"}, required | {"step"}),
                "dynamics_trajectory": ({"run_id"}, {"run_id"}),
            }
            assert DYNAMICS_TOOLS == schemas.keys()
            for tool in tools:
                if tool.name in schemas:
                    schema = tool.input_schema
                    fields, mandatory = schemas[tool.name]
                    assert set(schema["properties"]) == fields
                    assert set(schema.get("required", [])) == mandatory
                    assert schema["additionalProperties"] is False
                    if "wait" in fields:
                        assert schema["properties"]["wait"]["default"] is True
            tools = [
                t
                for t in tools
                if t.name not in RECOVERY_TOOLS | COSTING_TOOLS | DYNAMICS_TOOLS
            ]
            assert len(tools) == 15
            serialized = json.dumps(
                [t.model_dump(mode="json", by_alias=True) for t in tools],
            )
            # The original 11 tools occupied 11,933 bytes with default JSON spacing.
            print("MCP_BYTES", len(serialized.encode()))
            assert len(serialized.encode()) <= 14500
            tool = next(t for t in tools if t.name == "databank_validate_package")
            spec = tool.input_schema["properties"]["spec"]
            assert set(spec["required"]) == {"method", "components"}
            assert {
                "method",
                "components",
                "phases",
                "state",
                "bounds",
                "bips",
            } <= spec["properties"].keys()
            for tool in tools:
                if tool.name in TOOL_MODELS:
                    assert tool.input_schema == tool_input_schema(tool.name)
            assert {str(r.uri) for r in await client.list_resources()} == RESOURCES
            for uri in RESOURCES:
                data = json.loads((await client.read_resource(uri))[0].text)
                if uri.endswith("/status"):
                    assert data["rev"] == 0 and "test-editor" in data["mcp_clients"]
            prompts = await client.list_prompts()
            assert {p.name for p in prompts} == {
                "build_flowsheet",
                "diagnose_and_repair",
                "spec_flip",
                "optimize",
            }
            for prompt in prompts:
                text = (await client.get_prompt(prompt.name)).messages[0].content.text
                assert "max 3 EO solves" in text and "max 2 corrective actions" in text
                assert (
                    "Never repeat" in text
                    and "(rev, failure_fingerprint, action)" in text
                )

            async def call(name, **kwargs):
                return (await client.call_tool(name, kwargs)).structured_content

            assert (await call("catalog_search", query="Heater"))["entries"]
            assert (await call("apply_flowsheet_patch", **PATCH))["rev"] == 1
            activity = (await api.get("/api/activity")).json()
            assert activity[-1]["actor"] == "MCP:test-editor"
            conflict = await call("apply_flowsheet_patch", **PATCH)
            assert conflict["error"]["code"] == "REV_CONFLICT"
            disabled = await call("exec_kernel_python", code="result = 3")
            assert disabled["error"]["code"] == "EXEC_DISABLED"
            assert (await call("run_diagnostics", checks=["dm"]))["report"]["dof"] == 0
            progress = []

            async def record(value, total, message):
                progress.append((monotonic(), value, json.loads(message)))

            output = (
                await client.call_tool(
                    "solve_flowsheet", {"pipeline": "auto"}, progress_handler=record
                )
            ).structured_content
            assert output["status"] == "converged", output
            assert len(progress) >= 2 and progress[0][2]["job_id"] == output["job_id"]
            assert "initialize" in {event[2]["stage"] for event in progress}
            # Measure the throttle at the sender. HTTP buffering can delay the first notification.
            assert len(sent) == len(progress)
            assert all(b - a >= 0.5 for a, b in zip(sent, sent[1:]))
            assert progress[0][0] < sent[-1]
            latest = json.loads(
                (await client.read_resource("idaes://flowsheet/solve/latest"))[0].text
            )
            assert (
                latest["actor"] == "MCP:test-editor"
                and latest["job_id"] == output["job_id"]
            )

    asyncio.run(exercise())


@pytest.mark.integration
def test_stdio_boot_and_proxy(project):
    executable = Path(sys.executable).with_name("idaes-studio")
    assert discover(project) is None

    async def exercise():
        transport = StdioTransport(
            str(executable),
            ["mcp-stdio", "--project", str(project)],
            env={
                "PYTHONPATH": str(Path(__file__).resolve().parents[3]),
                "PATH": os.environ["PATH"],
            },
            keep_alive=False,
        )
        async with Client(
            transport,
            mode="legacy",
            init_timeout=60,
            client_info=Implementation(name="stdio-editor", version="1"),
        ) as proxy:
            info = discover(project)
            assert info
            async with _client(info["mcp_url"], project) as direct:
                tools = await proxy.list_tools()
                assert {t.name for t in tools} == EXPECTED_TOOLS
                assert {t.name: t.input_schema for t in tools} == {
                    t.name: t.input_schema for t in await direct.list_tools()
                }
                result = await proxy.call_tool("apply_flowsheet_patch", PATCH)
                assert result.structured_content["rev"] == 1
                async with httpx.AsyncClient(
                    base_url=info["url"], headers=_headers(project)
                ) as api:
                    activity = (await api.get("/api/activity")).json()
                    assert activity[-1]["actor"] == "MCP:stdio-editor"
                    assert (
                        "stdio-editor"
                        in (await api.get("/api/connect")).json()["mcp_clients"]
                    )

    discovery = project / ".idaes-studio/server.json"
    try:
        asyncio.run(exercise())
    finally:
        if discovery.exists():
            pid = json.loads(discovery.read_text())["pid"]
            os.kill(pid, signal.SIGTERM)

            async def shutdown():
                async with asyncio.timeout(15):
                    while discovery.exists():
                        await asyncio.sleep(0.05)

            asyncio.run(shutdown())


@pytest.mark.component
def test_connect_cli_and_api(project):
    files = [project / ".mcp.json", project / ".cursor/mcp.json"]
    old = {"other": {"command": "other"}}
    for path in files:
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"custom": 1, "mcpServers": old}))
    command = {
        "command": "idaes-studio",
        "args": ["mcp-stdio", "--project", str(project)],
    }

    def check(path):
        assert json.loads(path.read_text()) == {
            "custom": 1,
            "mcpServers": {**old, "idaes": command},
        }

    result = CliRunner().invoke(main, ["connect", "--project", str(project)])
    assert result.exit_code == 0, result.output
    assert "[mcp_servers.idaes]" in result.output and "Antigravity" in result.output
    for path in files:
        check(path)
        path.write_text(json.dumps({"custom": 1, "mcpServers": old}))

    async def exercise():
        async with _live(project) as (app, api):
            info = (await api.get("/api/connect")).json()
            assert info["url"] == info["mcp_url"] == app.state.server_info["mcp_url"]
            assert tomllib.loads(info["codex"])["mcp_servers"]["idaes"] == command
            assert json.loads(info["antigravity"])["mcpServers"]["idaes"] == command
            for client, path in zip(("claude", "cursor"), files):
                assert "idaes" not in json.loads(path.read_text())["mcpServers"]
                response = await api.post("/api/connect", json={"client": client})
                assert response.status_code == 200
                check(path)
            files[0].write_text("{")
            assert (
                await api.post("/api/connect", json={"client": "claude"})
            ).status_code == 422
            assert files[0].read_text() == "{"

    asyncio.run(exercise())


def _sse(*events):
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        text="".join("data: " + json.dumps(e) + "\n\n" for e in events),
    )


def _choice(finish=None, **delta):
    return {"choices": [{"delta": delta, "finish_reason": finish}]}


def _chat_events(response):
    assert response.status_code == 200 and response.headers["content-type"].startswith(
        "text/event-stream"
    )
    return [
        TypeAdapter(ChatEvent).validate_json(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]


@pytest.mark.integration
@pytest.mark.parametrize("backend", ["openai", "anthropic"])
def test_chat_through_mcp(project, monkeypatch, backend):
    requests = []

    def respond(request):
        body = json.loads(request.content)
        requests.append(body)
        assert {tool.get("function", tool)["name"] for tool in body["tools"]} == (
            EXPECTED_TOOLS
        )
        assert get_token(project) not in request.headers.values()
        if backend == "openai":
            assert request.url.path == "/v1/chat/completions"
            assert request.headers["authorization"] == "Bearer fake-key"
            if len(requests) == 1:
                first = dict(
                    index=0,
                    id="a",
                    function=dict(name="apply_flowsheet_patch", arguments="{"),
                )
                rest = dict(index=0, function=dict(arguments=json.dumps(PATCH)[1:]))
                return _sse(
                    _choice(tool_calls=[first]),
                    _choice(tool_calls=[rest]),
                    _choice("tool_calls"),
                )
            assert body["messages"][-1]["tool_call_id"] == "a"
            assert json.loads(body["messages"][-1]["content"])["rev"] == 1
            return _sse(_choice("stop", content="Applied."))
        assert request.url.path == "/v1/messages"
        assert request.headers["x-api-key"] == "fake-key"
        if len(requests) == 1:
            return _sse(
                dict(
                    type="content_block_start",
                    content_block=dict(
                        type="tool_use", id="a", name="apply_flowsheet_patch", input={}
                    ),
                ),
                dict(
                    type="content_block_delta",
                    delta=dict(type="input_json_delta", partial_json=json.dumps(PATCH)),
                ),
                dict(type="content_block_stop"),
                dict(type="message_stop"),
            )
        block = body["messages"][-1]["content"][0]
        assert block["tool_use_id"] == "a" and json.loads(block["content"])["rev"] == 1
        return _sse(
            dict(type="content_block_start", content_block=dict(type="text", text="")),
            dict(
                type="content_block_delta",
                delta=dict(type="text_delta", text="Applied."),
            ),
            dict(type="content_block_stop"),
            dict(type="message_stop"),
        )

    def factory(kind, model):
        cls = providers.OpenAI if kind == "openai" else providers.Anthropic
        return cls(
            model,
            "https://test.invalid/v1",
            "fake-key",
            transport=httpx.MockTransport(respond),
        )

    monkeypatch.setattr(providers, "get_provider", factory)
    seen = []
    guard = StudioGuard.__call__

    async def observe(self, scope, receive, send):
        if scope.get("path", "").startswith("/mcp") and scope["method"] == "POST":

            async def capture():
                message = await receive()
                if message.get("body"):
                    seen.append(json.loads(message["body"])["method"])
                return message

            return await guard(self, scope, capture, send)
        return await guard(self, scope, receive, send)

    monkeypatch.setattr(StudioGuard, "__call__", observe)

    async def exercise():
        async with _live(project) as (_, api):
            events = _chat_events(
                await api.post(
                    "/api/chat",
                    json=dict(
                        message="Set x to 9",
                        provider=backend,
                        model="test-model",
                        messages=[
                            dict(role="user", content="Hello"),
                            dict(role="assistant", content="Hi"),
                        ],
                    ),
                )
            )
            assert [e.type for e in events] == [
                "tool_call",
                "tool_result",
                "delta",
                "done",
            ], events
            assert "tools/list" in seen and seen.count("tools/call") == 1
            assert events[0].call_id == events[1].call_id == "a"
            assert events[1].result["rev"] == 1
            assert events[2].text == "Applied." and events[-1].tool_calls == 1
            activity = (await api.get("/api/activity")).json()
            assert activity[-1]["actor"] == "chat:test-model"

    asyncio.run(exercise())


@pytest.mark.component
def test_chat_call_limit(project, monkeypatch):
    def respond(request):
        messages = json.loads(request.content)["messages"]
        start = sum(m["role"] == "tool" for m in messages)
        calls = [
            dict(
                index=i - start,
                id=str(i),
                function=dict(
                    name="apply_flowsheet_patch",
                    arguments=json.dumps(dict(PATCH, expected_rev=i)),
                ),
            )
            for i in range(start, start + 7)
        ]
        return _sse(_choice("tool_calls", tool_calls=calls))

    provider = providers.OpenAI(
        "test", "http://localhost/v1", transport=httpx.MockTransport(respond)
    )
    monkeypatch.setattr(providers, "get_provider", lambda kind, model: provider)

    async def exercise():
        async with _live(project) as (_, api):
            events = _chat_events(
                await api.post(
                    "/api/chat", json={"message": "Test", "provider": "local"}
                )
            )
            assert [e.type for e in events] == ["tool_call", "tool_result"] * 20 + [
                "error",
                "done",
            ], events
            assert "20" in events[-2].error.message and events[-1].tool_calls == 20
            assert (await api.get("/api/status")).json()["rev"] == 20

    asyncio.run(exercise())


@pytest.mark.component
def test_incomplete_provider_turn_cannot_patch(project, monkeypatch):
    def respond(request):
        call = dict(
            index=0,
            id="a",
            function=dict(name="apply_flowsheet_patch", arguments=json.dumps(PATCH)),
        )
        return _sse(_choice(tool_calls=[call]))

    provider = providers.OpenAI(
        "test", "http://localhost/v1", transport=httpx.MockTransport(respond)
    )
    monkeypatch.setattr(providers, "get_provider", lambda kind, model: provider)

    async def exercise():
        async with _live(project) as (_, api):
            events = _chat_events(
                await api.post(
                    "/api/chat", json={"message": "Test", "provider": "local"}
                )
            )
            assert [e.type for e in events] == ["error", "done"]
            assert "stream ended" in events[0].error.message
            assert events[-1].tool_calls == 0
            assert (await api.get("/api/status")).json()["rev"] == 0

    asyncio.run(exercise())


@pytest.mark.component
def test_discovery_rejects_foreign_endpoint(project, monkeypatch):
    def unexpected_request(*args, **kwargs):
        pytest.fail("Studio bearer must stay on loopback")

    monkeypatch.setattr(httpx, "get", unexpected_request)
    get_token(project)
    discovery = project / ".idaes-studio/server.json"
    discovery.write_text(
        json.dumps(
            dict(
                port=8123,
                url="http://127.0.0.1:8123",
                mcp_url="https://test.invalid/mcp",
            )
        )
    )
    assert discover(project) is None
