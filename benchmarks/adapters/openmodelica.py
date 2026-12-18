"""Probe the compiler independently of model availability."""

import shutil
import subprocess
import sys

from benchmarks.contracts import CASE_IDS, Reply
from .neqsim import ROOT, serve


def get_worker_spec(config: dict[str, str | None]) -> dict:
    available = shutil.which("omc") is not None
    return dict(
        available=available,
        command=[sys.executable, "-m", "benchmarks.adapters.openmodelica"]
        if available
        else None,
        cwd=str(ROOT),
        env=None,
        reason=None if available else "OpenModelica compiler omc missing from PATH",
    )


def probe():
    if not shutil.which("omc"):
        return Reply(
            op="probe",
            status="unavailable",
            reason="OpenModelica compiler omc missing from PATH",
        )
    version = subprocess.check_output(
        ["omc", "--version"], text=True, timeout=10
    ).strip()
    return Reply(
        op="probe",
        status="ok",
        engine_version=version,
        capabilities=dict(cases=[]),
        optimization=dict(
            capability="unknown", evidence="Compiler version only", tested=False
        ),
    )


if __name__ == "__main__":
    serve(
        probe, {key: f"No matching Modelica model for {key}" for key in CASE_IDS}, None
    )
