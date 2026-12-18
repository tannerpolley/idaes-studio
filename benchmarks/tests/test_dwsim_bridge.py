"""Offline bridge guards and live DWSIM v11 evidence for the frozen cases."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from benchmarks import runner
from benchmarks.adapters import dwsim
from benchmarks.cases import CASES
from benchmarks.contracts import Reply, Request
from idaes_studio.parity.compare import external_closure
from idaes_studio.parity.contracts import LiveReference


@pytest.mark.unit
def test_missing_installation_and_tools(tmp_path, monkeypatch):
    monkeypatch.setenv("DWSIM_HOME", str(tmp_path))
    monkeypatch.setenv("PATH", "")
    spec = dwsim.get_worker_spec({})
    assert not spec["available"] and spec["command"] is spec["cwd"] is None
    assert spec["env"] == {} and "DWSIM.Automation.dll" in spec["reason"]
    for name in dwsim._ASSEMBLIES:
        (tmp_path / f"{name}.dll").touch()
    spec = dwsim.get_worker_spec({})
    assert not spec["available"] and "xvfb-run" in spec["reason"]


@pytest.mark.unit
@pytest.mark.parametrize("error", [RuntimeError, subprocess.SubprocessError, OSError])
def test_bridge_build_failure_records_each_cell(tmp_path, monkeypatch, error):
    for name in dwsim._ASSEMBLIES:
        (tmp_path / f"{name}.dll").touch()
    monkeypatch.setenv("DWSIM_HOME", str(tmp_path))
    monkeypatch.setattr(shutil, "which", lambda name: f"/tools/{name}")

    def fail(*args):
        raise error("bridge compile error")

    monkeypatch.setattr(dwsim, "_build", fail)
    run = runner.run(tmp_path, cases=["flash", "loop"], engines=["dwsim"])
    assert [cell.case for cell in run.cells] == ["flash", "loop"]
    for cell in run.cells:
        assert cell.status == "failed" and "bridge compile error" in cell.reason


@pytest.mark.unit
def test_column_export_uses_native_name_only_for_live_duties():
    source = dwsim._PROJECT.with_name("Program.cs").read_text()
    assert "Live ? obj.Name : obj.GraphicObject.Tag" in source
    for end, label in (("C", "condenser"), ("R", "reboiler")):
        assert f'Duty(Live ? $"{{Key(d)}}:{end}" : "{label}",' in source


@pytest.mark.unit
def test_build_guard_and_launch_paths(tmp_path, monkeypatch):
    home = tmp_path / "DWSIM home"
    home.mkdir()
    for name in dwsim._ASSEMBLIES:
        (home / f"{name}.dll").touch()
    config = {"DWSIM_HOME": str(home)}
    monkeypatch.setenv("DWSIM_HOME", str(tmp_path / "wrong"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setattr(shutil, "which", lambda name: f"/tools/{name}")
    builds = []

    def build(argv, **kwargs):
        assert kwargs["env"]["DWSIM_HOME"] == str(home)
        assert argv[:2] == ["/tools/dotnet", "build"]
        cache = Path(argv[argv.index("--artifacts-path") + 1])
        assert cache.is_relative_to(tmp_path / "cache")
        builds.append(cache)
        target = cache / "bin/Bridge/release"
        target.mkdir(parents=True, exist_ok=True)
        for suffix in ("dll", "deps.json", "runtimeconfig.json"):
            (target / f"Bridge.{suffix}").touch()
        if len(builds) == 1:  # A failed build can leave all three files behind.
            return subprocess.CompletedProcess(argv, 1, "SDK error")
        return subprocess.CompletedProcess(argv, 0, "")

    monkeypatch.setattr(subprocess, "run", build)
    with pytest.raises(RuntimeError, match="SDK error"):
        dwsim.get_worker_spec(config)
    spec = dwsim.get_worker_spec(config)
    assert spec["available"] and spec["cwd"] == spec["env"]["DWSIM_HOME"] == str(home)
    command = spec["command"]
    assert command[command.index("/tools/xvfb-run") + 1] == "-a"
    assert command[-2] == "/tools/dotnet" and Path(command[-1]).is_file()
    assert dwsim.get_worker_spec(config) == spec and len(builds) == 2
    Path(command[-1]).unlink()
    assert dwsim.get_worker_spec(config) == spec and len(builds) == 3


@pytest.mark.unit
@pytest.mark.parametrize("fault", ["stdout", "digest", "version"])
def test_bad_reference_does_not_replace_evidence(tmp_path, monkeypatch, fault):
    source = tmp_path / "trusted.dwxmz"
    source.write_bytes(b"sample")
    destination = tmp_path / "reference.json"
    destination.write_text("previous")
    payload = json.dumps(
        dict(
            version=2 if fault == "version" else 1,
            source_sha256="0" * 64
            if fault == "digest"
            else hashlib.sha256(source.read_bytes()).hexdigest(),
            engine_version="11",
            streams=[dict(source_id="a", role="feed", basis="ideal")],
        )
    )
    if fault == "stdout":
        payload = "chatter\n" + payload
    spec = dict(
        available=True,
        cwd=str(tmp_path),
        env={},
        command=[sys.executable, "-c", "import sys; print(sys.argv[1])", payload],
    )
    monkeypatch.setattr(dwsim, "get_worker_spec", lambda config: spec)
    with pytest.raises(ValueError):
        dwsim.export_live_reference(source, destination)
    assert destination.read_text() == "previous"


@pytest.fixture(scope="module")
def worker():
    home = Path(os.getenv("DWSIM_HOME") or "~/.local/opt/dwsim-11.0.1").expanduser()
    if not (home / "DWSIM.Automation.dll").is_file() or not all(
        shutil.which(tool) for tool in ("xvfb-run", "dotnet")
    ):
        pytest.skip("Live tests require DWSIM v11, .NET 10 SDK and xvfb-run")
    spec = dwsim.get_worker_spec({})
    assert spec["available"], spec["reason"]
    return spec


def exchange(worker, *requests):
    result = subprocess.run(
        worker["command"],
        cwd=worker["cwd"],
        env=os.environ | worker["env"],
        input="".join(r.model_dump_json() + "\n" for r in requests),
        capture_output=True,
        text=True,
        timeout=180,
        check=True,
    )
    replies = [Reply.model_validate_json(line) for line in result.stdout.splitlines()]
    assert [r.op for r in replies] == [r.op for r in requests], result.stderr
    return replies


@pytest.mark.benchmark
@pytest.mark.parametrize("key", CASES)
def test_live_case(worker, key):
    case = CASES[key]
    probe, prepared, *solves, closed = exchange(
        worker,
        Request(op="probe"),
        Request(op="prepare", case=case),
        Request(op="solve"),
        # Same worker, one forced warmup then three forced samples.
        *(Request(op="solve", force=True) for _ in range(4)),
        Request(op="close"),
    )
    assert closed.status == probe.status == prepared.status == "ok", prepared.reason
    assert probe.engine_version.startswith("11.") and key in probe.capabilities["cases"]
    assert prepared.spec_echo == case.specs
    package = (
        "PengRobinsonPropertyPackage" if case.kij == 0 else "RaoultPropertyPackage"
    )
    assert prepared.basis == dict(thermo=case.thermo, kij=case.kij, package=package)
    # Issue 7 screening targets, including 0.1% of inlet / gross duty scale.
    for reply in solves:
        assert reply.status == "solved", reply.reason
        assert reply.recalculated and reply.elapsed_ns > 0
        assert all(s.calculated for s in reply.streams)
        closure = external_closure(reply.streams, reply.duties)
        assert (
            max(
                closure.relative_mass,
                closure.relative_molar,
                closure.relative_energy,
                *closure.relative_component.values(),
            )
            < 0.001
        )
        streams = {s.source_id: s for s in reply.streams}
        duty = {d.source_id: d.value_W for d in reply.duties}
        if key == "loop":
            assert streams["product"].flow_mol_s == pytest.approx(10, rel=0.001)
            assert streams["recycle"].flow_mol_s == pytest.approx(10 / 3, rel=0.001)
            assert streams["recycle"].pressure_Pa == 101325
            assert streams["compressed"].pressure_Pa == 202650
            assert streams["cooled"].temperature_K == 310
            assert duty["cooler"] < 0 < duty["compressor"]
            assert (
                next(d.kind for d in reply.duties if d.source_id == "compressor")
                == "work"
            )
        elif key == "column":
            check_column(reply, streams)
            assert duty["condenser"] < 0 < duty["reboiler"]
        else:
            vapor, liquid = streams["vapor"], streams["liquid"]
            assert vapor.flow_mol_s > 0 and liquid.flow_mol_s > 0
            assert vapor.vapor_fraction == 1 and liquid.vapor_fraction == 0
            assert vapor.pressure_Pa == liquid.pressure_Pa == 101325
            assert vapor.z["71-43-2"] > 0.5 > liquid.z["71-43-2"]
            if key == "mixer-flash":
                assert streams["mixed"].z["71-43-2"] == pytest.approx(0.5, abs=0.001)
                assert streams["heated"].temperature_K == 368
                assert duty["mixer"] == duty["separator"] == 0 < duty["heater"]
            else:
                assert duty == {"flash": 0}


def check_column(reply, streams):
    stages = reply.stages
    assert [s.position for s in stages] == list(range(1, 13))
    distillate, bottoms = streams["distillate"], streams["bottoms"]
    assert (
        stages[0].temperature_K
        == distillate.temperature_K
        < bottoms.temperature_K
        == stages[-1].temperature_K
    )
    assert stages[0].x == distillate.z and stages[-1].x == bottoms.z
    for stage in stages:
        assert stage.liquid_mol_s > 0 and stage.vapor_mol_s >= 0
        assert stage.temperature_K > 0
        for phase in (stage.x, stage.y):
            assert phase.keys() == distillate.z.keys()
            assert sum(phase.values()) == pytest.approx(1, abs=0.001)
        assert stage.y["71-43-2"] > stage.x["71-43-2"]
    # Infer the feed location independently from each tray's total balance.
    for above, tray, below in zip(stages, stages[1:], stages[2:]):
        feed = (
            tray.liquid_mol_s
            + tray.vapor_mol_s
            - above.liquid_mol_s
            - below.vapor_mol_s
        )
        assert feed == pytest.approx(40 if tray.position == 6 else 0, abs=40 * 0.001)
    reflux = stages[0].liquid_mol_s / distillate.flow_mol_s
    boilup = stages[-1].vapor_mol_s / bottoms.flow_mol_s
    assert reply.residuals == {"L/D": reflux, "V/B": boilup}
    assert (reflux, boilup) == pytest.approx((1.4, 1.3), rel=0.001)


@pytest.mark.benchmark
def test_single_phase_does_not_pass_two_phase_flash(worker):
    # Subcooled BT gives a valid liquid-only split. Keep the result on failure.
    case = CASES["flash"].model_copy(deep=True)
    case.feeds[0].temperature_K = 300.0
    prepared, solve, close = exchange(
        worker,
        Request(op="prepare", case=case),
        Request(op="solve"),
        Request(op="close"),
    )
    assert prepared.status == close.status == "ok"
    assert solve.status == "failed" and "vapor" in solve.reason
    products = {s.source_id: s.flow_mol_s for s in solve.streams if s.role == "product"}
    assert products == {"vapor": 0, "liquid": 40}


@pytest.mark.benchmark
def test_failed_prepare_clears_previous_model(worker):
    case = CASES["flash"]
    invalid = case.model_copy(update={"thermo": "ideal"})
    first, rejected, solve, close = exchange(
        worker,
        Request(op="prepare", case=case),
        Request(op="prepare", case=invalid),
        Request(op="solve", force=True),
        Request(op="close"),
    )
    assert first.status == close.status == "ok"
    assert rejected.status == "unsupported" and solve.status == "failed"


@pytest.mark.benchmark
@pytest.mark.parametrize("number", ["01", "02", "07"])
def test_live_reference(worker, tmp_path, number):
    (source,) = Path(worker["cwd"]).glob(f"samples/Tutorial {number} - *.dwxmz")
    output = tmp_path / "live.json"
    reference = dwsim.export_live_reference(source, output)
    assert reference == LiveReference.model_validate_json(output.read_bytes())
    assert reference.source_sha256 == hashlib.sha256(source.read_bytes()).hexdigest()
    assert reference.engine_version.startswith("11.")
    streams = {s.tag: s for s in reference.streams}
    assert (
        len(streams)
        == len({s.source_id for s in reference.streams})
        == (6 if number == "07" else 3)
    )
    assert all(
        s.calculated and s.vapor_fraction == 0 and s.z == {"7732-18-5": 1}
        for s in streams.values()
    )
    if number == "01":
        assert streams["Outlet"].flow_kg_s == 150
        assert streams["Outlet"].temperature_K == pytest.approx(316.01, abs=0.1)
    elif number == "02":
        assert streams["Hot-Water"].temperature_K == pytest.approx(353.15, abs=0.1)
        assert streams["Cooled-Water"].temperature_K == pytest.approx(298.15, abs=0.1)
        cooling, heating = sorted(d.value_W for d in reference.duties)
        assert cooling < 0 < heating and heating == pytest.approx(-cooling, rel=0.001)
    else:
        # Frozen v11 one-pass residual, distinct from saved 1.00324 and ideal 1 kg/s.
        assert streams["Fresh-Feed"].flow_kg_s == 1
        assert streams["Product"].flow_kg_s == pytest.approx(1.000972, abs=0.0000005)
        assert streams["Recycle"].flow_kg_s == pytest.approx(3 / 7, rel=0.001)
        assert streams["Recycle-Return"].flow_kg_s == streams["Recycle"].flow_kg_s

        # Exercise the actual module entrypoint and both joins on the same solve.
        project = tmp_path / "converted"
        subprocess.run(
            [
                sys.executable,
                "-m",
                "idaes_studio.cli",
                "import-dwsim",
                str(source),
                "--project",
                str(project),
                "--validate",
                "--allow-if97-to-iapws95",
                "--reference",
                str(output),
            ],
            check=True,
        )
        report = json.loads((project / "import-report.json").read_text())
        assert report["status"] == "validated"
        saved, live = report["comparisons"]
        for row, kind, residual, verdict in (
            (saved, "saved", -0.00324, "target_miss"),
            (live, "live", -0.000972, "within_target"),
        ):
            assert row["reference_kind"] == kind
            assert row["reference_closure"]["mass_residual_kg_s"] == pytest.approx(
                residual
            )
            product = row["predictions"][streams["Product"].source_id]
            field = product["fields"]["flow_kg_s"]
            assert field["signed_delta"] == pytest.approx(residual)
            assert field["verdict"] == verdict
