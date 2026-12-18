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
"""Expose the Studio contracts through FastMCP without duplicating their schemas."""

import asyncio
from collections import Counter
from typing import Any

from fastmcp import FastMCP
from fastmcp.server.dependencies import get_context, get_http_headers
from fastmcp.server.middleware import Middleware
from fastmcp.tools import Tool, ToolResult
from pydantic import Field

from idaes_studio.contracts.mcp_io import TOOL_MODELS, tool_input_schema
from idaes_studio.mcp.tools_databank import register_databank_tools
from .prompts import PROMPTS
from .tools_costing import register_costing_tools
from .tools_distillation import register_distillation
from .tools_dynamics import register_dynamics_tools
from .tools_recovery import register_recovery_tools

_DESCRIPTIONS = {
    "catalog_search": "Find compatible packages, units and ports.",
    "apply_flowsheet_patch": "Preview or commit atomic edits at expected_rev.",
    "inspect_model": "Page through variables, equations, streams or status.",
    "run_diagnostics": "Check structure, scaling and numerical violations.",
    "initialize_flowsheet": "Initialize units or the flowsheet.",
    "solve_flowsheet": "Run the EO pipeline or a Pareto sweep.",
    "cancel_job": "Interrupt a running job and restore its checkpoint.",
    "snapshot_manage": "Save, restore, list, compare or delete snapshots.",
    "reload_workspace": "Rebuild after custom Python or hook edits.",
    "export_python": "Write a standalone IDAES script and optionally verify parity.",
    "exec_kernel_python": "Run trusted code only with --allow-exec. Defaults to rollback.",
}


def _client_name(ctx):
    headers = get_http_headers()
    actor = headers.get("x-studio-actor", "")
    if actor.startswith("chat:"):
        return actor
    params = ctx.session.client_params
    return (
        headers.get("x-studio-client")
        or ctx.client_id
        or (params and params.client_info.name)
        or headers.get("user-agent")
        or "unknown"
    )


class _Clients(Middleware):
    """Modern MCP has no persistent session. Expire idle names after a minute."""

    def __init__(self, clients):
        self.clients = clients
        self.expiry = {}
        self.active = Counter()

    def _expire(self, name):
        self.clients.discard(name)
        self.expiry.pop(name, None)

    async def on_request(self, context, call_next):
        ctx = context.fastmcp_context
        if ctx is None or ctx.request_context is None:
            return await call_next(context)
        name = _client_name(ctx)
        self.clients.add(name)
        self.active[name] += 1
        if name in self.expiry:
            self.expiry.pop(name).cancel()
        try:
            return await call_next(context)
        finally:
            self.active[name] -= 1
            if not self.active[name]:
                del self.active[name]
                self.expiry[name] = asyncio.get_running_loop().call_later(
                    60, self._expire, name
                )


class _StudioTool(Tool):
    service: Any = Field(exclude=True)

    async def run(self, arguments):
        ctx = get_context()
        name = _client_name(ctx)
        actor = name if name.startswith("chat:") else f"MCP:{name}"
        call = self.service.call_tool(self.name, arguments, actor=actor)
        if self.name == "solve_flowsheet" and arguments.get("wait", True):
            result = await self._solve(ctx, call)
        else:
            result = await call
        return ToolResult(structured_content=result)

    async def _solve(self, ctx, call):
        # Let dispatch validate and start the job first. Sample the same live
        # stage/iteration cache as /api/status without buffering solver output.
        task = asyncio.create_task(call)
        try:
            await asyncio.sleep(0)
            tick = 0
            while not task.done():
                progress = self.service.active_job
                if progress is not None:
                    await ctx.report_progress(tick, message=progress.model_dump_json())
                    tick += 1
                await asyncio.wait([task], timeout=0.5)
            return await task
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


def create_mcp(service):
    mcp = FastMCP("IDAES Studio", middleware=[_Clients(service.mcp_clients)])
    for name in TOOL_MODELS:
        mcp.add_tool(
            _StudioTool(
                name=name,
                parameters=tool_input_schema(name),
                description=_DESCRIPTIONS[name],
                service=service,
            )
        )
    register_dynamics_tools(mcp, service)
    register_recovery_tools(mcp, service, client_name=_client_name)
    register_costing_tools(mcp, service, client_name=_client_name)

    register_databank_tools(mcp)
    register_distillation(mcp, service, _client_name)

    @mcp.resource("idaes://workspace/manifest", mime_type="application/json")
    async def manifest():
        return service.document.model_dump(mode="json")

    @mcp.resource("idaes://flowsheet/topology", mime_type="application/json")
    async def topology():
        return (await service.get_projection()).topology

    @mcp.resource("idaes://flowsheet/status", mime_type="application/json")
    async def status():
        return await service.get_status()

    @mcp.resource("idaes://flowsheet/streams", mime_type="application/json")
    async def streams():
        view = await service.get_projection()
        return view.model_dump(mode="json", include={"streams"})["streams"]

    @mcp.resource("idaes://flowsheet/diagnostics", mime_type="application/json")
    async def diagnostics():
        return (await service.get_diagnostics()).model_dump(mode="json")

    @mcp.resource("idaes://flowsheet/solve/latest", mime_type="application/json")
    async def latest():
        run = service.latest_run
        return run.model_dump(mode="json") if run else {}

    for prompt in PROMPTS:
        mcp.prompt(prompt)
    return mcp
