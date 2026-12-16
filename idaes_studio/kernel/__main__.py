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
"""Private Studio model worker. No user code runs before log redirection."""

import argparse
import os
from pathlib import Path
import resource
import socket
import sys
import threading


def _configure(args):
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[name] = "1"
    if args.memory_limit_mb:
        _, hard = resource.getrlimit(resource.RLIMIT_AS)
        resource.setrlimit(resource.RLIMIT_AS, (args.memory_limit_mb * 1024**2, hard))
    studio = args.project.resolve() / ".idaes-studio"
    if studio.is_symlink():
        raise ValueError("Unsafe Studio runtime directory")
    studio.mkdir(exist_ok=True)
    log = os.open(
        studio / "kernel.log",
        os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW,
        0o600,
    )
    try:
        for fd in (1, 2):
            os.dup2(log, fd)
    finally:
        os.close(log)
    sys.stdout = open(1, "w", buffering=1, encoding="utf-8", closefd=False)
    sys.stderr = open(2, "w", buffering=1, encoding="utf-8", closefd=False)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--ipc-fd", type=int, required=True)
    parser.add_argument("--allow-exec", action="store_true")
    parser.add_argument("--memory-limit-mb", type=int)
    for option in ("--generation", "--rev", "--state-seq"):
        parser.add_argument(option, type=int, default=0)
    args = parser.parse_args()
    _configure(args)

    from idaes.studio.contracts.kernel_msgs import (
        JobProgress,
        KernelEvent,
        KernelRequest,
        KernelResponse,
        encode_frame,
        read_frame,
    )
    from .session import KernelSession

    with socket.socket(fileno=args.ipc_fd) as sock:
        sock.set_inheritable(False)
        write_lock = threading.Lock()

        def send(message):
            try:
                frame = encode_frame(message)
            except ValueError as exc:
                if isinstance(message, KernelEvent):
                    if message.event == "progress":
                        job_id = (
                            message.payload.job_id
                            if isinstance(message.payload, JobProgress)
                            else "unknown"
                        )
                        fallback = KernelEvent(
                            type="event",
                            event="progress",
                            request_id=message.request_id,
                            payload=JobProgress(
                                job_id=job_id,
                                stage="error",
                                message=str(exc),
                            ),
                        )
                    else:
                        fallback = KernelEvent(
                            type="event",
                            event=message.event,
                            request_id=message.request_id,
                            payload={"truncated": True, "error": str(exc)},
                        )
                    frame = encode_frame(fallback)
                else:
                    frame = encode_frame(
                        KernelResponse(
                            type="response",
                            request_id=message.request_id,
                            ok=False,
                            error=dict(code="INTERNAL_ERROR", message=str(exc)),
                        )
                    )
            with write_lock:
                sock.sendall(frame)

        try:
            session = KernelSession(
                args.project,
                allow_exec=args.allow_exec,
                generation=args.generation,
                rev=args.rev,
                state_seq=args.state_seq,
                on_event=send,
            )
        except Exception as exc:
            send(
                KernelResponse(
                    type="response",
                    request_id="startup",
                    ok=False,
                    error=dict(code="BUILD_ERROR", message=str(exc)),
                )
            )
            raise
        send(session.hello)
        try:
            while True:
                request = read_frame(sock)
                if not isinstance(request, KernelRequest):
                    raise ValueError("Expected a kernel request")
                session.submit(request, send)
        except (EOFError, ConnectionError):
            pass
        finally:
            session.close()


if __name__ == "__main__":
    main()
