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
"""Loopback-only Studio ASGI application and CLI server."""

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from importlib import import_module
from pathlib import Path
import socket
import sys
import webbrowser

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from idaes_studio import DEFAULT_PORT
from .rest import create_router
from .security import StudioGuard, ensure_token, remove_server_json, write_server_json
from .service import StudioService
from .supervisor import StudioError

_STATIC = Path(__file__).resolve().parents[1] / "static"


def _optional(name):
    # Both MCP and chat require FastMCP 4 and HTTPX2.
    if sys.version_info < (3, 11):
        return None
    try:
        return import_module(name)
    except ModuleNotFoundError as exc:
        if exc.name != name:
            raise
        return None


async def _heartbeat(hub):
    while True:
        await asyncio.sleep(15)
        hub.emit("heartbeat")


def create_app(
    project_dir,
    *,
    port=0,
    allow_exec=False,
    enable_watcher=True,
    mount_mcp=True,
    extra_lifespans=None,
    allow_testserver=False,
    host="127.0.0.1",
    open_browser=False
):
    """S7 provides mcp.create_mcp(service) and optional create_router(service)
    in the mcp and chat packages. Routers own their complete /api paths.
    """
    if host not in ("127.0.0.1", "localhost", "[::1]"):
        raise ValueError("Studio requires a loopback host")
    token = ensure_token(project_dir)
    service = StudioService(
        project_dir, allow_exec=allow_exec, enable_watcher=enable_watcher
    )
    lifespans = list(extra_lifespans or [])

    @asynccontextmanager
    async def lifespan(app):
        async with AsyncExitStack() as stack:
            stack.push_async_callback(service.close)
            await service.start()
            info = write_server_json(project_dir, port, host)
            app.state.server_info = info
            stack.callback(remove_server_json, project_dir, info)
            for factory in lifespans:
                await stack.enter_async_context(factory(app))
            heartbeat = asyncio.create_task(_heartbeat(service.hub))
            try:
                if open_browser:
                    await asyncio.to_thread(
                        webbrowser.open, info["url"] + "/#token=" + token
                    )
                yield
            finally:
                heartbeat.cancel()
                with suppress(asyncio.CancelledError):
                    await heartbeat

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.service = service
    app.add_middleware(
        StudioGuard,
        token=token,
        port=port,
        allow_testserver=allow_testserver,
        ipv6=host == "[::1]",
    )

    @app.exception_handler(StudioError)
    async def studio_error(request, exc):
        status = {
            "JOB_RUNNING": 409,
            "REV_CONFLICT": 409,
            "EXEC_DISABLED": 403,
            "INTERNAL_ERROR": 500,
        }.get(exc.code, 422)
        return JSONResponse(
            {"error": exc.error.model_dump(mode="json")}, status_code=status
        )

    mcp = _optional("idaes_studio.mcp") if mount_mcp else None
    chat = _optional("idaes_studio.chat")
    if mcp:
        app.state.mcp = mcp.create_mcp(service)
        transport = app.state.mcp.http_app(path="/")
        lifespans.insert(0, transport.lifespan)
        app.mount("/mcp", transport)
    for plugin in (mcp, chat):
        if hasattr(plugin, "create_router"):
            app.include_router(plugin.create_router(service))
    app.include_router(
        create_router(
            service,
            connect=not hasattr(mcp, "create_router"),
            chat=not hasattr(chat, "create_router"),
        )
    )

    static = _STATIC
    if (static / "index.html").is_file():
        if (static / "assets").is_dir():
            app.mount("/assets", StaticFiles(directory=static / "assets"))

        @app.get("/{path:path}")
        async def index(path: str):
            if path.split("/")[0] in ("api", "mcp", "ws"):
                raise HTTPException(404)
            return FileResponse(static / "index.html")

    return app


def serve(
    project_dir,
    *,
    host="127.0.0.1",
    port=DEFAULT_PORT,
    allow_exec=False,
    open_browser=True
):
    import uvicorn

    if host not in ("127.0.0.1", "localhost", "[::1]"):
        raise ValueError("Studio requires a loopback host")
    family = socket.AF_INET6 if host == "[::1]" else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.bind(("::1" if family == socket.AF_INET6 else "127.0.0.1", port))
        sock.listen()
        app = create_app(
            project_dir,
            host=host,
            port=sock.getsockname()[1],
            allow_exec=allow_exec,
            open_browser=open_browser,
        )
        # WebSocket URLs carry a token. Keep them out of uvicorn's request logs.
        config = uvicorn.Config(
            app, access_log=False, log_level="warning", proxy_headers=False
        )
        uvicorn.Server(config).run(sockets=[sock])


run_server = serve
