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
"""Debounced project source watcher."""

import asyncio
from pathlib import Path

from watchfiles import awatch

from idaes.studio.workspace import code_fingerprint
from .supervisor import StudioError


class WorkspaceWatcher:
    def __init__(self, service):
        self.service = service
        self.root = service.project_dir
        self._stop = asyncio.Event()
        self._ready = asyncio.Event()

    def _source(self, change, path):
        try:
            relative = Path(path).relative_to(self.root)
        except ValueError:
            return False
        return bool(relative.parts) and (
            relative == Path("hooks.py")
            or (
                relative.parts[0] == "custom"
                and relative.suffix == ".py"
                and not {"__pycache__", ".idaes-studio", "snapshots"}.intersection(
                    relative.parts
                )
            )
        )

    async def start(self):
        self._task = asyncio.create_task(self._run())
        ready = asyncio.create_task(self._ready.wait())
        done, _ = await asyncio.wait(
            [ready, self._task], return_when=asyncio.FIRST_COMPLETED
        )
        if self._task in done:
            ready.cancel()
            self._task.result()

    async def close(self):
        self._stop.set()
        await self._task

    async def _run(self):
        try:
            await self._watch(None)
        except RuntimeError as exc:
            # Shared hosts can exhaust the per-user inotify instance quota.
            if self._ready.is_set() or "Too many open files" not in str(exc):
                raise
            await self._watch(True)

    async def _watch(self, polling):
        async for changes in awatch(
            self.root,
            watch_filter=self._source,
            force_polling=polling,
            poll_delay_ms=100,
            debounce=300,
            step=80,
            stop_event=self._stop,
            rust_timeout=150,
            yield_on_timeout=True,
        ):
            self._ready.set()
            if (
                not changes
                or code_fingerprint(self.root) == self.service.loaded_fingerprint
            ):
                continue
            while not self._stop.is_set():
                try:
                    await self.service.reload_workspace(
                        preserve_values=True, actor="watcher"
                    )
                    break
                except StudioError as exc:
                    if exc.code != "JOB_RUNNING":
                        break  # Service has published the build diagnostics.
                    await self.service.wait_for_job()
