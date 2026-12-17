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
"""Discover or launch one local Studio server and relay MCP over stdio."""

import fcntl
import json
from pathlib import Path
import subprocess
import sys
import time

import click
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.server import create_proxy
from fastmcp.server.dependencies import get_context
import httpx
import httpx2

from idaes_studio.server.security import read_token
from idaes_studio.workspace.project import project_path


def discover(project_dir):
    """Never send the project bearer to a URL supplied by the workspace."""
    path = project_path(project_dir, ".idaes-studio/server.json")
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
        port = int(info["port"])
        if not 0 < port <= 65535:
            return None
        url = f"http://127.0.0.1:{port}"
        if info["url"] != url or info["mcp_url"] != url + "/mcp":
            return None
        response = httpx.get(
            url + "/api/status",
            headers={"Authorization": "Bearer " + read_token(project_dir)},
            timeout=1,
            trust_env=False,
        )
        response.raise_for_status()
        status = response.json()
        if status["alive"]:
            return dict(info, mcp_clients=status["mcp_clients"])
    except (OSError, ValueError, TypeError, KeyError, httpx.HTTPError):
        pass
    return None


def _ensure_server(project_dir):
    runtime = project_path(project_dir, ".idaes-studio")
    runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Two editors may open the same project at once. Serialize discovery and
    # boot, then release the lock before entering the stdio loop.
    with project_path(project_dir, runtime / "launch.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if info := discover(project_dir):
            return info
        executable = Path(sys.executable).with_name("idaes-studio")
        log = project_path(project_dir, runtime / "server.log")
        with log.open("ab") as stream:
            process = subprocess.Popen(
                [
                    str(executable),
                    "serve",
                    "--project",
                    str(project_dir),
                    "--no-open",
                    "--port",
                    "0",
                ],
                stdin=subprocess.DEVNULL,
                stdout=stream,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        deadline = time.monotonic() + 60
        while process.poll() is None and time.monotonic() < deadline:
            if info := discover(project_dir):
                return info
            time.sleep(0.2)
        if process.poll() is None:
            process.terminate()
            process.wait()
        raise click.ClickException(f"Studio did not become ready. See {log}")


def _proxy_http(**kwargs):
    # FastMCP 4.2 uses httpx2 for the transport. Forward the stdio peer's
    # declared identity rather than attributing every editor to the proxy.
    params = get_context().session.client_params
    if params:
        kwargs["headers"]["X-Studio-Client"] = params.client_info.name
    kwargs.setdefault("timeout", httpx2.Timeout(10, read=None))
    return httpx2.AsyncClient(trust_env=False, **kwargs)


def mcp_stdio(project_dir):
    project_dir = Path(project_dir).resolve()
    info = _ensure_server(project_dir)
    transport = StreamableHttpTransport(
        info["mcp_url"],
        headers={"Authorization": "Bearer " + read_token(project_dir)},
        httpx_client_factory=_proxy_http,
    )
    create_proxy(transport, name="IDAES Studio").run(
        transport="stdio", show_banner=False
    )
