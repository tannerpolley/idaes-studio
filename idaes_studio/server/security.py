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
"""Local discovery and shared HTTP / WebSocket access control."""

import json
import os
import secrets
from tempfile import NamedTemporaryFile

from starlette.datastructures import Headers, QueryParams
from starlette.responses import JSONResponse
from starlette.websockets import WebSocket

import idaes
from idaes.studio.workspace.project import atomic_write_text, project_path


def _private(project_dir, name):
    directory = project_path(project_dir, ".idaes-studio")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return project_path(project_dir, directory / name)


def read_token(project_dir):
    path = _private(project_dir, "token")
    path.chmod(0o600)
    token = path.read_text(encoding="ascii").strip()
    if not token or not token.isprintable() or " " in token:
        raise ValueError("Invalid Studio token file")
    return token


def ensure_token(project_dir):
    path = _private(project_dir, "token")
    if not path.exists():
        # Publish a complete 0600 file without replacing a concurrent creator.
        with NamedTemporaryFile(dir=path.parent) as stream:
            stream.write(secrets.token_urlsafe(32).encode())
            stream.flush()
            try:
                os.link(stream.name, path)
            except FileExistsError:
                pass
    return read_token(project_dir)


def write_server_json(project_dir, port, host="127.0.0.1"):
    url = f"http://{host}:{port}"
    info = dict(
        pid=os.getpid(),
        port=port,
        url=url,
        mcp_url=url + "/mcp",
        version=idaes.__version__,
    )
    atomic_write_text(_private(project_dir, "server.json"), json.dumps(info))
    return info


def remove_server_json(project_dir, info):
    path = _private(project_dir, "server.json")
    if path.exists() and json.loads(path.read_text()) == info:
        path.unlink()


class StudioGuard:
    """Reject ambiguous headers before routing, including mounted ASGI apps."""

    def __init__(self, app, *, token, port, allow_testserver=False, ipv6=False):
        self.app = app
        self.token = token.encode()
        self.hosts = {f"{host}:{port}" for host in ("127.0.0.1", "localhost")}
        if ipv6:
            self.hosts.add(f"[::1]:{port}")
        self.origins = {"http://" + host for host in self.hosts}
        if allow_testserver:
            self.hosts.add("testserver")

    def _check(self, scope):
        headers = Headers(scope=scope)
        hosts, origins = headers.getlist("host"), headers.getlist("origin")
        if len(hosts) != 1 or hosts[0] not in self.hosts:
            return 421
        if origins and (len(origins) != 1 or origins[0] not in self.origins):
            return 403
        ws = scope["type"] == "websocket"
        if not ws and scope["path"].split("/")[1] not in {"api", "mcp", "ws"}:
            return
        auth = headers.getlist("authorization")
        if len(auth) == 1 and auth[0].startswith("Bearer "):
            token = auth[0][7:]
        elif ws and not auth:
            tokens = QueryParams(scope["query_string"]).getlist("token")
            token = tokens[0] if len(tokens) == 1 else ""
        else:
            return 401
        if not secrets.compare_digest(token.encode(), self.token):
            return 401

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            status = self._check(scope)
            if status:
                response = JSONResponse(
                    {
                        "detail": {
                            401: "Unauthorized",
                            403: "Forbidden",
                            421: "Misdirected Request",
                        }[status]
                    },
                    status_code=status,
                )
                if scope["type"] == "http":
                    return await response(scope, receive, send)
                socket = WebSocket(scope, receive, send)
                if "websocket.http.response" in scope.get("extensions", {}):
                    return await socket.send_denial_response(response)
                return await socket.close(code=1008)
            # Starlette mounts expect a trailing slash. Keep the discovery URL
            # usable by clients that do not follow POST redirects.
            if scope["path"] == "/mcp":
                scope = dict(scope, path="/mcp/", raw_path=b"/mcp/")
        await self.app(scope, receive, send)
