"""Run one isolated process per cell. Keep the cold result even if retiming fails."""

import hashlib
import os
import platform
import select
import signal
import subprocess
import sys
from pathlib import Path
from time import monotonic, perf_counter_ns

from idaes_studio.parity.compare import compare_streams, external_closure
from .adapters import get_adapter
from .cases import CASES, COLUMN_FIXTURE
from .contracts import (
    CASE_IDS,
    ENGINES,
    BenchmarkRun,
    Cell,
    Manifest,
    Reply,
    Request,
    Timing,
)

ROOT = Path(__file__).resolve().parents[1]


def config():
    return dict(
        studio_python=sys.executable,
        benchmark_python=os.getenv(
            "BENCHMARK_PYTHON", str(ROOT / ".venv-benchmarks/bin/python")
        ),
        DWSIM_HOME=os.getenv("DWSIM_HOME"),
    )


def version(*command):
    try:
        result = subprocess.run(
            command, cwd=ROOT, capture_output=True, text=True, timeout=10, check=True
        )
        return (result.stdout or result.stderr).strip().splitlines()[0]
    except (OSError, subprocess.SubprocessError, IndexError):
        return None


def manifest(cases, engines, cells, settings):
    hashes = {
        key: hashlib.sha256(CASES[key].model_dump_json().encode()).hexdigest()
        for key in cases
    }
    paths = [ROOT / "benchmarks/requirements.lock"]
    if "column" in cases:
        paths.append(COLUMN_FIXTURE)
    for path in paths:
        hashes[str(path.relative_to(ROOT))] = hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
    cpu = next(
        (
            line.partition(":")[2].strip()
            for line in Path("/proc/cpuinfo").read_text().splitlines()
            if line.startswith("model name")
        ),
        platform.machine(),
    )
    ipopt = next(
        (
            c.probe.capabilities.get("ipopt")
            for c in cells
            if c.engine == "studio" and c.probe and c.probe.status == "ok"
        ),
        None,
    )
    return Manifest(
        git_revision=version("git", "rev-parse", "HEAD") or "unknown",
        input_hashes=hashes,
        cpu=cpu,
        threads=dict(
            affinity=len(os.sched_getaffinity(0)),
            **{
                key: os.getenv(key)
                for key in (
                    "OMP_NUM_THREADS",
                    "MKL_NUM_THREADS",
                    "OPENBLAS_NUM_THREADS",
                    "NUMEXPR_NUM_THREADS",
                )
            },
        ),
        interpreters={
            k: dict(path=v, version=version(v, "--version"))
            for k, v in settings.items()
            if k.endswith("_python")
        },
        java=version("java", "-version"),
        sdk=version("dotnet", "--version"),
        native_dependencies=dict(
            platform=platform.platform(),
            libc=list(platform.libc_ver()),
            DWSIM_HOME=settings["DWSIM_HOME"],
            ipopt=version(ipopt, "-v") if ipopt else None,
        ),
        engine_versions={
            e: next(
                (
                    c.probe.engine_version
                    for c in cells
                    if c.engine == e and c.probe and c.probe.engine_version
                ),
                None,
            )
            for e in engines
        },
        solver_settings={
            f"{c.case}/{c.engine}": c.prepare.capabilities for c in cells if c.prepare
        },
        logs=[name for c in cells for name in c.logs],
    )


def exchange(proc, request, timeout, record):
    proc.stdin.write(request.model_dump_json().encode() + b"\n")
    proc.stdin.flush()
    deadline = monotonic() + timeout
    data = bytearray()
    while not data.endswith(b"\n"):
        remaining = deadline - monotonic()
        if remaining <= 0 or not select.select([proc.stdout], [], [], remaining)[0]:
            raise TimeoutError(f"{request.op} exceeded {timeout}s")
        chunk = os.read(proc.stdout.fileno(), 65536)
        if not chunk:
            raise RuntimeError(f"worker exited during {request.op}")
        data.extend(chunk)
    record.write(data)
    record.flush()
    reply = Reply.model_validate_json(data)
    if reply.op != request.op:
        raise ValueError(f"Expected {request.op}, got {reply.op}")
    return reply


def evaluate(cell):
    result = cell.solve
    column = cell.case == "column" and cell.engine == "studio"
    cell.closure = external_closure(
        result.streams,
        result.duties,
        studio_column=column,
        verified=result.residuals.get("balances", {}).get("passed") is True,
    )
    by_id = {s.source_id: s for s in result.streams}
    case = CASES[cell.case]
    checks = cell.checks

    def flow(key):
        return by_id[key].flow_mol_s if key in by_id else None

    if case.checks.get("both_phases"):
        checks["both_phases"] = all(
            isinstance(flow(k), float) and flow(k) > 0 for k in ("vapor", "liquid")
        )
    if cell.case == "mixer-flash":
        z = by_id["mixed"].z.get("71-43-2") if "mixed" in by_id else None
        checks["mixed_z_benzene"] = (
            isinstance(z, float) and abs(z - case.checks["mixed_z_benzene"]) <= 0.001
        )
    if cell.case == "loop":
        for key in ("product", "recycle"):
            expected = case.checks[key + "_mol_s"]
            checks[key + "_mol_s"] = (
                isinstance(flow(key), float)
                and abs(flow(key) - expected) <= 0.001 * expected
            )
    if cell.case == "column":
        stages = {s.position: s for s in result.stages}
        checks["profile_positions"] = len(result.stages) == 12 and set(stages) == set(
            range(1, 13)
        )
        for key, pos, attr, product in [
            ("reflux_ratio", 1, "liquid_mol_s", "distillate"),
            ("boilup_ratio", 12, "vapor_mol_s", "bottoms"),
        ]:
            rate = getattr(stages.get(pos), attr, None)
            denom = flow(product)
            ratio = (
                rate / denom
                if isinstance(rate, float) and isinstance(denom, float) and denom > 0
                else None
            )
            checks[key + "_actual"] = ratio
            checks[key] = (
                ratio is not None
                and abs(ratio - case.specs[key]) <= 0.001 * case.specs[key]
            )
        if column:
            checks["closure"] = cell.closure.passed
            targets = case.checks["studio_endpoints"]
            for key, obs in dict(
                top_K=getattr(stages.get(1), "temperature_K", None),
                bottom_K=getattr(stages.get(12), "temperature_K", None),
                distillate_mol_s=flow("distillate"),
                bottoms_mol_s=flow("bottoms"),
            ).items():
                checks[key] = (
                    isinstance(obs, float)
                    and abs(obs - targets[key]) <= targets["abs_tol"]
                )


def run_cell(case, engine, out, spec, timeout=180):
    if not spec["available"]:
        return Cell(
            case=case,
            engine=engine,
            status="unavailable",
            reason=spec["reason"] or "Worker missing",
        )
    prefix = f"{case}-{engine}"
    logs = [prefix + ".log", prefix + ".jsonl"]
    cell = Cell(
        case=case, engine=engine, status="failed", reason="Incomplete run", logs=logs
    )
    with (out / logs[0]).open("wb") as log, (out / logs[1]).open("wb") as record:
        start = perf_counter_ns()
        proc = None
        try:
            proc = subprocess.Popen(
                spec["command"],
                cwd=spec["cwd"],
                env=os.environ | (spec["env"] or {}),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=log,
                start_new_session=True,
            )
            samples = []
            for i, op in enumerate(
                ["probe", "prepare", "solve", "solve", "solve", "solve", "solve"]
            ):
                request = Request(
                    op=op, case=CASES[case] if op == "prepare" else None, force=i > 2
                )
                reply = exchange(proc, request, timeout, record)
                if i <= 2:
                    setattr(cell, op, reply)
                if reply.status not in ("ok", "solved"):
                    cell.status, cell.reason = reply.status, reply.reason
                    break
                if i == 2:
                    cold = perf_counter_ns() - start
                    evaluate(cell)
                if request.force and reply.recalculated is not True:
                    raise ValueError(
                        "Forced solve did not confirm recalculation (possible cached no-op)"
                    )
                if i > 3:
                    samples.append(reply.elapsed_ns)
            else:
                cell.timing = Timing(
                    cold_ns=cold,
                    solve_ns=cell.solve.elapsed_ns,
                    forced_ns=tuple(samples),
                )
                cell.status, cell.reason = "solved", ""
            close = exchange(proc, Request(op="close"), timeout, record)
            if close.status != "ok":
                raise RuntimeError(close.reason)
            if proc.wait(timeout=timeout):
                raise RuntimeError(f"worker exit {proc.returncode}")
        except (TimeoutError, subprocess.TimeoutExpired) as exc:
            cell.status, cell.reason = "timed_out", str(exc)
        except Exception as exc:
            cell.status, cell.reason = "failed", str(exc) or type(exc).__name__
        finally:
            if proc:
                if proc.poll() is None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                proc.wait()
                proc.stdout.close()
                proc.stdin.close()
    if not (out / logs[0]).stat().st_size:
        (out / logs[0]).unlink()
        cell.logs.remove(logs[0])
    return cell


def compare(cells):
    refs = {c.case: c for c in cells if c.engine == "studio" and c.closure}
    for c in cells:
        ref = refs.get(c.case)
        if not ref or c is ref or not c.closure:
            continue
        r, a = ref.solve, c.solve
        matched = all(
            c.prepare.basis.get(k) == v
            for k, v in ref.prepare.basis.items()
            if k in ("thermo", "kij")
        )
        try:
            c.parity = compare_streams(
                r.streams,
                a.streams,
                reference_kind="benchmark",
                reference_engine="studio",
                actual_engine=c.engine,
                reference_duties=r.duties,
                actual_duties=a.duties,
                reference_stages=r.stages,
                actual_stages=a.stages,
                matched=matched,
            )
            c.parity.reference_closure = ref.closure
            c.parity.actual_closure = c.closure
        except ValueError as exc:
            c.status, c.reason = "failed", str(exc)


def run(out, cases=CASE_IDS, engines=ENGINES, timeout=180):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    settings = config()
    cells = []
    for engine in engines:
        try:
            spec = get_adapter(engine).get_worker_spec(settings)
        except (ImportError, OSError) as exc:
            spec = dict(available=False, reason=str(exc))
        except (RuntimeError, subprocess.SubprocessError) as exc:
            cells.extend(
                Cell(case=key, engine=engine, status="failed", reason=str(exc))
                for key in cases
            )
            continue
        if engine == "dwsim" and spec["available"]:
            settings["DWSIM_HOME"] = spec["cwd"]
        for case in cases:
            cells.append(run_cell(case, engine, out, spec, timeout))
    compare(cells)
    return BenchmarkRun(
        cases=list(cases),
        engines=list(engines),
        cells=cells,
        manifest=manifest(cases, engines, cells, settings),
    )
