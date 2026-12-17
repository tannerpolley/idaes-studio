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
"""Multiplex worker replies by request ID while progress continues to arrive."""

from concurrent.futures import Future
import logging
import os
from queue import Queue
import socket
import subprocess
import sys
from threading import Lock, Thread
from uuid import uuid4

from idaes_studio.contracts.kernel_msgs import (
    KernelEvent,
    KernelRequest,
    WorkerHello,
    encode_frame,
    read_frame,
)


class KernelClient:
    """One worker per client. Use submit for asynchronous requests, or request to wait.

    Events arrive on events.get() or on_event(event) on the reader thread. Callbacks
    must not block that thread waiting for a response.
    """

    def __init__(
        self,
        project_dir,
        *,
        allow_exec=False,
        generation=0,
        rev=0,
        state_seq=0,
        on_event=None,
        startup_timeout=60,
        memory_limit_mb=None
    ):
        self.events = Queue()
        self._on_event = on_event or self.events.put
        self._pending = {}
        self._lock = Lock()
        self._send_lock = Lock()
        self._closed = False
        self._socket, worker = socket.socketpair()
        args = [
            sys.executable,
            "-m",
            "idaes_studio.kernel",
            "--project",
            os.fspath(project_dir),
            "--ipc-fd",
            str(worker.fileno()),
            "--generation",
            str(generation),
            "--rev",
            str(rev),
            "--state-seq",
            str(state_seq),
        ]
        if allow_exec:
            args.append("--allow-exec")
        if memory_limit_mb is not None:
            args.extend(["--memory-limit-mb", str(memory_limit_mb)])
        try:
            with worker:
                env = dict(
                    os.environ,
                    OMP_NUM_THREADS="1",
                    OPENBLAS_NUM_THREADS="1",
                    MKL_NUM_THREADS="1",
                )
                self.process = subprocess.Popen(
                    args, pass_fds=(worker.fileno(),), env=env
                )
            self._socket.settimeout(startup_timeout)
            self.hello = read_frame(self._socket)
            if not isinstance(self.hello, WorkerHello):
                raise RuntimeError(self.hello.error.message)
            self._socket.settimeout(None)
        except BaseException:
            self.close()
            raise
        self._reader = Thread(target=self._receive, daemon=True)
        self._reader.start()

    def _receive(self):
        try:
            while True:
                msg = read_frame(self._socket)
                if isinstance(msg, KernelEvent):
                    try:
                        self._on_event(msg)
                    except Exception:
                        logging.getLogger(__name__).exception(
                            "Kernel event callback failed"
                        )
                else:
                    with self._lock:
                        future = self._pending.pop(msg.request_id, None)
                    if future is not None and future.set_running_or_notify_cancel():
                        future.set_result(msg)
        except Exception as error:
            with self._lock:
                self._closed = True
                pending, self._pending = self._pending, {}
            for future in pending.values():
                if future.set_running_or_notify_cancel():
                    future.set_exception(error)

    def submit(self, method, params=None, *, request_id=None):
        request = KernelRequest(
            type="request",
            method=method,
            params=params or {},
            request_id=request_id or uuid4().hex,
        )
        frame = encode_frame(request)
        future = Future()
        with self._lock:
            if self._closed:
                raise EOFError("Kernel client closed")
            if request.request_id in self._pending:
                raise ValueError("Duplicate kernel request ID")
            self._pending[request.request_id] = future
        try:
            with self._send_lock:
                self._socket.sendall(frame)
        except OSError:
            with self._lock:
                self._pending.pop(request.request_id, None)
            raise
        return future

    def request(self, method, params=None, *, timeout=None, request_id=None):
        return self.submit(method, params, request_id=request_id).result(timeout)

    def close(self):
        try:
            self._socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self._socket.close()
        if hasattr(self, "process"):
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
