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
"""Optional local Studio runtime. Importing this package starts no services."""

from importlib import import_module
from pathlib import Path

DEFAULT_PORT = 8000


class StudioUnavailable(ImportError):
    """A Studio runtime component is unavailable."""


def _entrypoint(component, name):
    module_name = f"idaes.studio.{component}"
    try:
        module = import_module(module_name)
    except ModuleNotFoundError as exc:
        if exc.name and exc.name.startswith("idaes.studio."):
            raise StudioUnavailable(f"{exc.name} is not implemented yet.") from exc
        if exc.name in {
            "fastapi",
            "uvicorn",
            "fastmcp",
            "mcp",
            "watchfiles",
            "httpx",
            "yaml",
        }:
            raise StudioUnavailable("Install idaes-pse[studio] to use Studio.") from exc
        raise
    try:
        return getattr(module, name)
    except AttributeError as exc:
        raise StudioUnavailable(
            f"{module_name}.{name} is not implemented yet."
        ) from exc


def launch(
    project_dir,
    *,
    host="127.0.0.1",
    port=DEFAULT_PORT,
    allow_exec=False,
    open_browser=True,
):
    """Serve a trusted project on loopback, loading the web stack on demand."""
    if host != "127.0.0.1":
        raise ValueError("Studio serves only on 127.0.0.1")
    return _entrypoint("server", "serve")(
        project_dir=Path(project_dir),
        host=host,
        port=port,
        allow_exec=allow_exec,
        open_browser=open_browser,
    )
