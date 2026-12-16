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
"""Own the active worker and prepare replacements off the event loop."""

import asyncio
from pathlib import Path

from idaes.studio.contracts.diagnostics import ModelProjection
from idaes.studio.contracts.kernel_msgs import ErrorDetail
from idaes.studio.contracts.mcp_io import ReloadWorkspaceOutput
from idaes.studio.kernel import KernelClient
from idaes.studio.workspace import load_flowsheet
from idaes.studio.workspace.project import project_path


class StudioError(Exception):
    """Same structured error for REST and MCP."""

    def __init__(self, code, message, **details):
        self.error = ErrorDetail(code=code, message=message, details=details)
        self.code = code
        super().__init__(message)


def result(reply):
    if not reply.ok:
        raise StudioError(reply.error.code, reply.error.message, **reply.error.details)
    return reply.result


class KernelSupervisor:
    def __init__(self, project_dir, *, allow_exec=False, on_event=None):
        self.project_dir = Path(project_dir).resolve()
        self.allow_exec = allow_exec
        self.on_event = on_event
        self.client = None

    @property
    def generation(self):
        return self.client.hello.generation if self.client else 0

    @property
    def pid(self):
        return self.client.hello.pid if self.client else None

    @property
    def alive(self):
        return self.client is not None and self.client.process.poll() is None

    async def request(self, method, params=None):
        return result(await asyncio.wrap_future(self.client.submit(method, params)))

    async def start(self):
        return await self.reload_workspace(preserve_values=False)

    async def close(self):
        if self.client:
            client, self.client = self.client, None
            await asyncio.to_thread(client.close)

    def _build(self, generation, rev, seq, values):
        # The kernel imports referenced modules only. Check unused sources too.
        for path in project_path(self.project_dir, "custom").rglob("*.py"):
            if "__pycache__" not in path.parts:
                compile(
                    project_path(self.project_dir, path).read_bytes(), str(path), "exec"
                )
        doc = load_flowsheet(project_path(self.project_dir, "flowsheet.yaml"))
        candidate = KernelClient(
            self.project_dir,
            allow_exec=self.allow_exec,
            generation=generation,
            rev=rev,
            state_seq=seq,
            on_event=self.on_event,
        )
        try:
            loaded, missing = [], []
            if values is not None:
                transfer = result(
                    candidate.request("import_values", {"variables": values})
                )
                missing = transfer["missing"]
                skipped = set(transfer["skipped"])
            view = ModelProjection.model_validate(
                result(candidate.request("get_projection"))
            )
            if values is not None:
                loaded = [
                    v.name
                    for v in view.variables
                    if v.name in values and v.name not in skipped
                ]
            report = ReloadWorkspaceOutput(
                generation=generation,
                rev=view.rev,
                state_seq=view.state_seq,
                loaded=loaded,
                missing=missing,
            )
            return candidate, doc, view, report
        except BaseException:
            candidate.close()
            raise

    async def reload_workspace(self, preserve_values=True, *, values=None):
        old = self.client
        rev = seq = 0
        if old:
            status = await self.request("status")
            rev, seq = status["rev"] + 1, status["state_seq"]
            if preserve_values:
                values = await self.request("export_values")
            if values is None:
                seq += 1
        try:
            candidate, doc, view, report = await asyncio.to_thread(
                self._build, self.generation + 1, rev, seq, values
            )
        except Exception as exc:
            raise StudioError(
                "BUILD_ERROR",
                str(exc),
                generation=self.generation,
                pid=self.pid,
                diagnostics=[str(exc)],
            ) from exc
        self.client, self.document, self.projection = candidate, doc, view
        if old:
            await asyncio.to_thread(old.close)
        return report

    def snapshot_projection(self, name):
        # Recompute streams, residuals and KPIs from the complete checkpoint in
        # isolation. No restore or mutation ever reaches the live kernel.
        with KernelClient(self.project_dir) as preview:
            restored = result(
                preview.request("snapshot_manage", dict(action="restore", name=name))
            )
            meta = restored["snapshots"][0]
            view = ModelProjection.model_validate(
                result(preview.request("get_projection"))
            )
            view.rev, view.state_seq = meta["rev"], meta["state_seq"]
            return view
