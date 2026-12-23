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
"""Ordered WebSocket fan-out. Only the application event loop writes here."""

import asyncio
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timezone

from anyio import create_task_group
from pydantic import TypeAdapter
from starlette.websockets import WebSocketDisconnect

from idaes_studio.contracts.events import WsEvent

_EVENT = TypeAdapter(WsEvent)


class EventHub:
    def __init__(self, capacity=512):
        self.seq = self.rev = self.state_seq = 0
        self.history = deque(maxlen=capacity)
        self.activity = deque(maxlen=200)
        self._clients = set()
        self._rows = []
        self._timer = None
        self._next_batch = 0

    def emit(self, kind, /, actor="server", **data):
        event = _EVENT.validate_python(
            dict(
                type=kind,
                seq=self.seq + 1,
                rev=self.rev,
                state_seq=self.state_seq,
                timestamp=datetime.now(timezone.utc),
                actor=actor,
                **data
            )
        )
        self.seq = event.seq
        self.history.append(event)
        if kind == "activity_logged":
            self.activity.append(event)
        for queue in self._clients:
            if queue.full():
                # A slow reader reconnects and either replays or resyncs.
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(None)
            else:
                queue.put_nowait(event)
        return event

    def iterations(self, job_id, actor, rows):
        loop = asyncio.get_running_loop()
        self._rows.extend(rows)
        if self._timer is None:
            delay = self._next_batch - loop.time()
            if delay <= 0:
                self._flush(job_id, actor)
            else:
                self._timer = asyncio.create_task(
                    self._delayed_flush(delay, job_id, actor)
                )

    async def _delayed_flush(self, delay, job_id, actor):
        await asyncio.sleep(delay)
        self._flush(job_id, actor)

    def _flush(self, job_id, actor):
        self._timer = None
        rows, self._rows = self._rows, []
        self.emit("solve_iteration", actor, job_id=job_id, iterations=rows)
        self._next_batch = asyncio.get_running_loop().time() + 0.1

    async def finish_iterations(self):
        # The final batch precedes SolveFinished even for sub-100 ms jobs.
        if self._timer:
            await self._timer

    @contextmanager
    def subscribe(self, since=None):
        queue = asyncio.Queue(maxsize=self.history.maxlen + 1)
        self._clients.add(queue)
        try:
            if since is not None:
                if since > self.seq or self.seq - since > len(self.history):
                    self.emit("resync_required", reason="Event history unavailable")
                else:
                    for event in self.history:
                        if event.seq > since:
                            queue.put_nowait(event)
            yield queue
        finally:
            self._clients.remove(queue)

    async def connect(self, ws, since=None):
        with self.subscribe(since) as queue:
            await ws.accept()

            async with create_task_group() as group:

                async def send():
                    try:
                        while True:
                            event = await queue.get()
                            if event is None:
                                await ws.close(code=1013)
                                return
                            await ws.send_text(event.model_dump_json())
                    except (WebSocketDisconnect, OSError):
                        pass
                    finally:
                        group.cancel_scope.cancel()

                group.start_soon(send)
                while (await ws.receive())["type"] != "websocket.disconnect":
                    pass
                group.cancel_scope.cancel()
