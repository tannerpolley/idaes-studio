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
from functools import lru_cache
from pathlib import Path

from idaes_studio.parity.contracts import LiveReference

_PROJECT = Path(__file__).resolve().parents[1] / "dotnet" / "Bridge.csproj"


@lru_cache
def _build(dotnet: str, home: str, cache: Path) -> str:
    cache.mkdir(parents=True, exist_ok=True)
    dll = cache / "bin/Bridge/release/Bridge.dll"
    # Serialize the incremental SDK build across simultaneous runner processes.
    with (cache / "build.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        result = subprocess.run(
            [dotnet, "build", str(_PROJECT), "-c", "Release", "--artifacts-path", str(cache)],
            env=os.environ | {"DWSIM_HOME": home},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=180,
        )
        if result.returncode or not dll.is_file():
            raise RuntimeError(f"DWSIM worker build failed: {result.stdout[-2000:]}")
    return str(dll)


def get_worker_spec(config: dict[str, str | None]) -> dict:
    def unavailable(reason):
        return dict(available=False, command=None, cwd=None, env=None, reason=reason)

    root = config.get("DWSIM_HOME") or os.getenv("DWSIM_HOME")
    home = (Path(root) if root else Path.home() / ".local/opt/dwsim-11.0.1").expanduser().resolve()
    for assembly in ("Automation", "Interfaces", "Thermodynamics", "UnitOperations", "SharedClasses"):
        if not (home / f"DWSIM.{assembly}.dll").is_file():
            return unavailable(f"Missing DWSIM.{assembly}.dll under DWSIM_HOME={home}")
    dotnet = shutil.which("dotnet")
    xvfb = shutil.which("xvfb-run")
    if not dotnet or not xvfb:
        return unavailable("DWSIM requires the .NET 10 SDK and xvfb-run")
    cache = Path(os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache")
    key = hashlib.sha256(f"{_PROJECT}:{home}".encode()).hexdigest()[:16]
    try:
        dll = _build(dotnet, str(home), cache.resolve() / "idaes-studio/dwsim" / key)
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        return unavailable(str(exc))
    # Some xvfb-run versions merge stderr into stdout. Save the protocol pipe
    # across the launcher and restore it only for the worker. Pass paths as argv.
    command = [
        "/bin/sh", "-c", 'exec "$@" 3>&1 >&2', "launch",
        xvfb, "-a", "/bin/sh", "-c", 'exec "$@" >&3 3>&-', "worker", dotnet, dll,
    ]
    return dict(available=True, command=command, cwd=str(home),
                env={"DWSIM_HOME": str(home)}, reason=None)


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
