"""Exercise versioned pipes in the core and isolated benchmark interpreters."""

import os
from pathlib import Path
import subprocess
import sys

import pytest

from benchmarks.adapters import biosteam, neqsim, openmodelica
from benchmarks.cases import CASES
from benchmarks.contracts import Reply, Request


def exchange(command, *requests, cwd=None, env=None):
    requests = (Request(op="probe"), *requests, Request(op="close"))
    result = subprocess.run(
        command,
        input="".join(r.model_dump_json() + "\n" for r in requests),
        capture_output=True,
        text=True,
        timeout=120,
        cwd=cwd,
        env=env,
        check=True,
    )
    replies = [Reply.model_validate_json(line) for line in result.stdout.splitlines()]
    assert [r.op for r in replies] == [r.op for r in requests], result.stderr
    assert replies[-1].status == "ok"
    return replies[:-1]


@pytest.mark.unit
def test_core_imports_and_interpreter_discovery(tmp_path):
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
from benchmarks.adapters import neqsim, biosteam, openmodelica
assert not set(sys.modules).intersection({'neqsim','jpype','biosteam','thermosteam','OMPython'})
""",
        ],
        check=True,
    )
    for adapter in (neqsim, biosteam):
        spec = adapter.get_worker_spec({"benchmark_python": str(tmp_path / "absent")})
        assert not spec["available"] and spec["reason"] and spec["command"] is None


@pytest.mark.unit
@pytest.mark.parametrize("engine", ["neqsim", "biosteam"])
def test_missing_python_package(engine):
    command = [
        sys.executable,
        "-c",
        f"import sys, runpy; sys.modules['{engine}'] = None; "
        f"runpy.run_module('benchmarks.adapters.{engine}', run_name='__main__')",
    ]
    probe, prepare = exchange(command, Request(op="prepare", case=CASES["flash"]))
    assert probe.status == prepare.status == "unavailable"
    assert engine in probe.reason or "jpype" in probe.reason


@pytest.mark.unit
def test_omc_missing_and_no_matching_model(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    command = [sys.executable, "-m", "benchmarks.adapters.openmodelica"]
    assert not openmodelica.get_worker_spec({})["available"]
    (probe,) = exchange(command)
    assert probe.status == "unavailable" and "omc" in probe.reason
    compiler = tmp_path / "omc"
    compiler.write_text('#!/bin/sh\n[ "$1" = --version ] || exit 1\necho "OM test"\n')
    compiler.chmod(0o755)
    spec = openmodelica.get_worker_spec({})
    probe, prepare, solve = exchange(
        spec["command"], Request(op="prepare", case=CASES["flash"]), Request(op="solve")
    )
    assert probe.engine_version == "OM test"
    assert prepare.status == "unsupported" and "Modelica" in prepare.reason
    assert solve.status == "failed"


def benchmark_python():
    if python := os.environ.get("BENCHMARK_PYTHON"):
        return python
    # Linked worktrees share the main checkout's isolated interpreter.
    git_dir = subprocess.check_output(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], text=True
    )
    return str(Path(git_dir.strip()).parent / ".venv-benchmarks/bin/python")


@pytest.mark.benchmark
@pytest.mark.parametrize(
    "adapter,key", [(neqsim, "flash"), (neqsim, "loop"), (biosteam, "mixer-flash")]
)
def test_live(adapter, key):
    spec = adapter.get_worker_spec({"benchmark_python": benchmark_python()})
    if not spec["available"]:
        pytest.skip(spec["reason"])
    case = CASES[key]
    unsupported = [
        c for c in CASES.values() if c.thermo != case.thermo or c.id == "column"
    ]
    probe, prepare, cold, forced, *rest = exchange(
        spec["command"],
        Request(op="prepare", case=case),
        Request(op="solve"),
        Request(op="solve", force=True),
        *(Request(op="prepare", case=c) for c in unsupported),
        Request(op="solve"),
        cwd=spec["cwd"],
    )
    assert probe.status == "ok" and key in probe.capabilities["cases"]
    assert prepare.basis["thermo"] == case.thermo and prepare.spec_echo == case.specs
    assert all(r.status == "unsupported" and r.reason for r in rest[:-1])
    assert rest[-1].status == "failed"  # No stale solve after unsupported prepare.
    assert cold.status == forced.status == "solved", (cold.reason, forced.reason)
    assert (
        forced.recalculated
        and cold.streams == forced.streams
        and cold.duties == forced.duties
    )
    streams = {s.source_id: s for s in cold.streams}
    duties = {d.source_id: d.value_W for d in cold.duties}
    feeds = [s for s in cold.streams if s.role == "feed"]
    products = [s for s in cold.streams if s.role == "product"]
    for cas in case.components:
        assert sum(s.flow_mol_s * s.z[cas] for s in products) == pytest.approx(
            sum(s.flow_mol_s * s.z[cas] for s in feeds), rel=1e-6
        )
    assert sum(s.enthalpy_flow_W for s in products) == pytest.approx(
        sum(s.enthalpy_flow_W for s in feeds) + sum(duties.values()), rel=1e-6
    )
    if key == "loop":
        assert streams["product"].flow_mol_s == pytest.approx(10)
        assert streams["recycle"].flow_mol_s == pytest.approx(10 / 3)
        assert streams["recycle"].pressure_Pa == pytest.approx(101325)
        assert streams["compressed"].pressure_Pa == pytest.approx(202650)
        assert streams["product"].temperature_K == pytest.approx(310)
        assert streams["split"].enthalpy_flow_W == pytest.approx(
            streams["recycle"].enthalpy_flow_W
        )
        assert duties["compressor"] > 0 > duties["cooler"]
    else:
        assert all(
            s.flow_mol_s > 0 and s.pressure_Pa == pytest.approx(101325)
            for s in products
        )
        assert (
            streams["vapor"].vapor_fraction == 1
            and streams["liquid"].vapor_fraction == 0
        )
        assert streams["vapor"].z["71-43-2"] > 0.5 > streams["liquid"].z["71-43-2"]
        if key == "mixer-flash":
            assert streams["mixed"].z["71-43-2"] == pytest.approx(0.5)
            assert streams["vapor"].temperature_K == pytest.approx(368)
            assert duties["heater"] > 0
        else:
            assert duties["flash"] == 0 and streams["liquid"].temperature_K < 380
