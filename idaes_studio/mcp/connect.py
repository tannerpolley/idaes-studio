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
"""Configure project-local stdio clients without persisting credentials."""

import json
from pathlib import Path
from typing import Literal

import click
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from idaes_studio.workspace.project import atomic_write_text, project_path
from .stdio_bridge import discover

_FILES = {"claude": ".mcp.json", "cursor": ".cursor/mcp.json"}


class _Selection(BaseModel):
    client: Literal["claude", "cursor"]


def _settings(project_dir):
    args = ["mcp-stdio", "--project", str(Path(project_dir).resolve())]
    config = {"mcpServers": {"idaes": {"command": "idaes-studio", "args": args}}}
    return {
        "config": config,
        "codex": '[mcp_servers.idaes]\ncommand = "idaes-studio"\nargs = '
        + json.dumps(args, ensure_ascii=False),
        "antigravity": json.dumps(config, indent=2),
    }


def connect_clients(project_dir, client=None):
    settings = _settings(project_dir)
    for name in ([client] if client else _FILES):
        path = project_path(project_dir, _FILES[name])
        path.parent.mkdir(parents=True, exist_ok=True)
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        if not isinstance(data, dict) or not isinstance(
            data.setdefault("mcpServers", {}), dict
        ):
            raise ValueError(f"Expected a JSON object with mcpServers in {path}")
        data["mcpServers"].update(settings["config"]["mcpServers"])
        atomic_write_text(path, json.dumps(data, indent=2) + "\n")
    return settings


def connect(project_dir):
    try:
        settings = connect_clients(project_dir)
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo("Wrote .mcp.json and .cursor/mcp.json")
    click.echo("Codex (~/.codex/config.toml)\n" + settings["codex"])
    click.echo("Antigravity\n" + settings["antigravity"])
    if server := discover(project_dir):
        click.echo(server["mcp_url"])
        click.echo("Active clients: " + ", ".join(server["mcp_clients"]))


def create_router(service):
    router = APIRouter()

    @router.get("/api/connect")
    async def connection(request: Request):
        url = request.app.state.server_info["mcp_url"]
        return dict(
            url=url,
            mcp_url=url,
            mcp_clients=sorted(service.mcp_clients),
            **_settings(service.project_dir),
        )

    @router.post("/api/connect")
    async def configure(request: Request, body: _Selection):
        try:
            connect_clients(service.project_dir, body.client)
        except (OSError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
        return await connection(request)

    return router
