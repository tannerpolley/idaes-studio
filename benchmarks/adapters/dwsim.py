"""Linux DWSIM v11 worker discovery and trusted live reference export.

Run python -m benchmarks.adapters.dwsim INPUT.dwxmz OUTPUT.json only on
trusted files. DWSIM automation may execute content embedded in a flowsheet.
"""

import argparse
import fcntl
import hashlib
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

from idaes_studio.parity.contracts import LiveReference

_PROJECT = Path(__file__).resolve().parents[1] / "dotnet" / "Bridge.csproj"
_ASSEMBLIES = (
    "DWSIM.Automation",
    "DWSIM.Interfaces",
    "DWSIM.Thermodynamics",
    "DWSIM.UnitOperations",
    "DWSIM.SharedClasses",
    "CapeOpen",
)


def _build(dotnet: str, home: str, cache: Path) -> str:
    cache.mkdir(parents=True, exist_ok=True)
    dll = cache / "bin/Bridge/release/Bridge.dll"
    outputs = [
        dll,
        dll.with_suffix(".runtimeconfig.json"),
        dll.with_suffix(".deps.json"),
    ]
    # Serialize the incremental SDK build across simultaneous runner processes.
    with (cache / "build.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        complete = cache / "build.ok"
        if complete.is_file() and all(path.is_file() for path in outputs):
            return str(dll)
        complete.unlink(missing_ok=True)
        result = subprocess.run(
            [
                dotnet,
                "build",
                str(_PROJECT),
                "-c",
                "Release",
                "--artifacts-path",
                str(cache),
            ],
            env=os.environ | {"DWSIM_HOME": home},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=180,
        )
        if result.returncode or not all(path.is_file() for path in outputs):
            raise RuntimeError(f"DWSIM worker build failed: {result.stdout[-2000:]}")
        complete.touch()
    return str(dll)


def get_worker_spec(config: dict[str, str | None]) -> dict:
    def unavailable(reason):
        return dict(available=False, command=None, cwd=None, env={}, reason=reason)

    root = config.get("DWSIM_HOME") or os.getenv("DWSIM_HOME")
    home = (
        (Path(root) if root else Path.home() / ".local/opt/dwsim-11.0.1")
        .expanduser()
        .resolve()
    )
    assemblies = [home / f"{name}.dll" for name in _ASSEMBLIES]
    for path in assemblies:
        if not path.is_file():
            return unavailable(f"Missing {path.name} under DWSIM_HOME={home}")
    dotnet = shutil.which("dotnet")
    xvfb = shutil.which("xvfb-run")
    if not dotnet or not xvfb:
        return unavailable("DWSIM requires the .NET 10 SDK and xvfb-run")
    cache = Path(os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache")
    try:
        # Isolate revisions and installations, including in-place DWSIM upgrades.
        digest = hashlib.sha256(str(home).encode())
        for path in [_PROJECT, *_PROJECT.parent.glob("*.cs")]:
            digest.update(path.read_bytes())
        for path in assemblies:
            digest.update(str(path.stat().st_mtime_ns).encode())
        key = digest.hexdigest()[:16]
        dll = _build(dotnet, str(home), cache.resolve() / "idaes-studio/dwsim" / key)
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        return unavailable(str(exc))
    # Some xvfb-run versions merge stderr into stdout. Save the protocol pipe
    # across the launcher and restore it only for the worker. Pass paths as argv.
    command = [
        "/bin/sh",
        "-c",
        'exec "$@" 3>&1 >&2',
        "launch",
        xvfb,
        "-a",
        "/bin/sh",
        "-c",
        'exec "$@" >&3 3>&-',
        "worker",
        dotnet,
        dll,
    ]
    return dict(
        available=True,
        command=command,
        cwd=str(home),
        env={"DWSIM_HOME": str(home)},
        reason=None,
    )


def export_live_reference(dwxmz_path, out_json) -> LiveReference:
    """Solve a trusted local file once, preserving the native recycle residual."""
    source = Path(dwxmz_path).resolve(strict=True)
    destination = Path(out_json)
    if source.suffix.lower() != ".dwxmz" or source == destination.resolve():
        raise ValueError("Expected a trusted .dwxmz input and separate JSON output")
    spec = get_worker_spec({})
    if not spec["available"]:
        raise RuntimeError(spec["reason"])
    with subprocess.Popen(
        [*spec["command"], "--reference", str(source)],
        cwd=spec["cwd"],
        env=os.environ | spec["env"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    ) as proc:
        try:
            stdout, stderr = proc.communicate(timeout=180)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            raise
        if proc.returncode:
            raise RuntimeError(stderr.decode(errors="replace")[-3000:])
    reference = LiveReference.model_validate_json(stdout)
    if reference.source_sha256 != hashlib.sha256(source.read_bytes()).hexdigest():
        raise ValueError("Source changed during DWSIM calculation")
    destination.write_text(reference.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return reference


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dwxmz_path", type=Path)
    parser.add_argument("out_json", type=Path)
    args = parser.parse_args()
    try:
        export_live_reference(args.dwxmz_path, args.out_json)
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
