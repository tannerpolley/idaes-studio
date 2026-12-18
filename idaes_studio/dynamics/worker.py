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
"""One JSON request on stdin, newline-delimited JSON on a dedicated descriptor."""

import json
import os
import signal
import sys
from time import monotonic


def main():
    protocol = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())

    def emit(event):
        print(
            json.dumps(event, allow_nan=False, separators=(",", ":")),
            file=protocol,
            flush=True,
        )

    def timeout(*_):
        raise TimeoutError("Dynamic job deadline exceeded")

    def stop(*_):
        raise SystemExit(1)

    deadline = monotonic() + 600
    signal.signal(signal.SIGTERM, stop)
    if hasattr(signal, "SIGALRM"):
        signal.signal(signal.SIGALRM, timeout)
        signal.alarm(600)
    try:
        from .engine import Request, execute

        request = Request.model_validate_json(sys.stdin.buffer.read(), strict=True)
        if request.document.dynamic is None:
            raise ValueError("Missing dynamic configuration")
        execute(request, emit, deadline)
    except Exception as exc:
        emit({"error": dict(code="VALIDATION_ERROR", message=str(exc), details={})})


if __name__ == "__main__":
    main()
