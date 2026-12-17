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
"""Build and restore versioned example solutions through the Studio kernel."""

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import gzip
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
import json
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from . import catalog


def cache_dir(id):
    data = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share")
    return (
        Path(
            os.getenv("IDAES_STUDIO_EXAMPLE_CACHE")
            or data / "idaes-studio/example-cache"
        )
        / id
    )


def _key(recipe):
    return sha256(json.dumps(asdict(recipe), sort_keys=True).encode()).hexdigest()


def _versions(recipe):
    import idaes

    versions = {"idaes": idaes.__version__, "pyomo": version("pyomo")}
    if recipe.package != "idaes":
        try:
            versions[recipe.package] = version(recipe.package)
        except PackageNotFoundError:
            # Source checkouts on PYTHONPATH may have no distribution metadata.
            from importlib.util import find_spec

            origin = Path(find_spec(recipe.package).origin)
            versions[recipe.package] = f"{origin}:{origin.stat().st_mtime_ns}"
    return versions


def _read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return None


def read_canvas(id):
    return _read(cache_dir(id) / "canvas.json")


def write_canvas(id, canvas):
    from idaes.studio.workspace import atomic_write_text

    root = cache_dir(id)
    root.mkdir(parents=True, exist_ok=True)
    atomic_write_text(root / "canvas.json", json.dumps(canvas))


def metadata(recipe):
    root = cache_dir(recipe.id)
    meta = _read(root / "meta.json")
    if not meta or not (root / "values.json.gz").is_file():
        return None
    residual = meta.get("max_residual")
    if (
        meta.get("recipe_key") == _key(recipe)
        and meta.get("versions") == _versions(recipe)
        and meta.get("termination") == "optimal"
        and meta.get("dof") == 0
        and isinstance(residual, (int, float))
        and math.isfinite(residual)
        and residual >= 0
    ):
        return meta
    return None


def read_values(recipe, meta):
    if meta:
        try:
            with gzip.open(
                cache_dir(recipe.id) / "values.json.gz", "rt", encoding="utf-8"
            ) as stream:
                values = json.load(stream)
            if isinstance(values, dict):
                return values
        except (OSError, EOFError, ValueError):
            pass
    return None


def max_residual(view):
    return max(
        (
            abs(eq.residual) if eq.residual is not None else math.inf
            for eq in view.equations
            if eq.active and eq.lb == eq.ub
        ),
        default=0.0,
    )


def _publish(recipe, meta, values):
    root = cache_dir(recipe.id)
    root.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root.parent, prefix=recipe.id + ".tmp-") as tmp:
        entry = Path(tmp) / "entry"
        entry.mkdir()
        with gzip.open(entry / "values.json.gz", "wt", encoding="utf-8") as stream:
            json.dump(values, stream, allow_nan=False)
        (entry / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        canvas = read_canvas(recipe.id)
        if canvas is not None:
            (entry / "canvas.json").write_text(json.dumps(canvas), encoding="utf-8")
        previous = Path(tmp) / "previous"
        if root.exists():
            os.replace(root, previous)
        try:
            os.replace(entry, root)
        except BaseException:
            if previous.exists():
                os.replace(previous, root)
            raise


def _labels(manifest):
    labels = []
    for package in manifest["property_packages"]:
        name = package["type_id"].lower()
        eos = {phase.get("eos") for phase in package["phases"]}
        if "peng_robinson" in eos:
            label = "Peng–Robinson"
        elif "soave_redlich_kwong" in eos:
            label = "Soave–Redlich–Kwong"
        elif "btx" in name and "ideal" in eos:
            label = "Ideal vapor–liquid (BTX)"
        elif "iapws95" in name:
            label = "Steam tables (IAPWS-95)"
        else:
            label = ", ".join(package["components"]) or "Process fluid"
        if label not in labels:
            labels.append(label)
    return labels


def build_entry(recipe, timeout=900):
    from idaes.studio.contracts.kernel_msgs import KernelRequest
    from idaes.studio.kernel.session import KernelSession

    with TemporaryDirectory() as tmp:
        catalog.stage(recipe, tmp)
        session = KernelSession(tmp)

        def call(method, **params):
            reply = session.handle(
                KernelRequest(
                    type="request", request_id=method, method=method, params=params
                )
            )
            if not reply.ok:
                raise RuntimeError(reply.error.message)
            return reply.result

        try:
            start = monotonic()
            for method in ("initialize_flowsheet", "solve_flowsheet"):
                result = call(method, timeout_s=timeout)
                if result["status"] != "converged":
                    break
            view = session.projection
            termination = (result.get("run") or {}).get(
                "termination_condition"
            ) or result["status"]
            # SolverRuntime only reports convergence for SolutionStatus.optimal.
            if (
                method == "solve_flowsheet"
                and result["status"] == "converged"
                and termination == "convergenceCriteriaSatisfied"
            ):
                termination = "optimal"
            values = call("export_values")
            meta = dict(
                recipe_key=_key(recipe),
                versions=_versions(recipe),
                termination=termination,
                dof=view.dof,
                units=len(view.topology["units"]),
                arcs=len(view.topology["arcs"]),
                variables=len(values),
                max_residual=max_residual(view),
                solve_time_s=monotonic() - start,
                created_at=datetime.now(timezone.utc).isoformat(),
                thermodynamics=_labels(call("manifest")),
            )
            if (
                result["status"] == "converged"
                and termination == "optimal"
                and view.dof == 0
                and math.isfinite(meta["max_residual"])
            ):
                _publish(recipe, meta, values)
            else:
                meta["error"] = result.get("error") or "Unverified solution"
            return meta
        finally:
            session.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--id", action="extend", nargs="+")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--timeout", type=float, default=900)
    args = parser.parse_args()
    recipes = {r.id: r for r in catalog.recipes()}
    failed = False
    for id in (recipes if args.all or not args.id else args.id):
        try:
            outcome = build_entry(recipes[id], args.timeout)
        except Exception as exc:
            outcome = dict(termination="failed", max_residual=None, error=str(exc))
        print(id, json.dumps(outcome), flush=True)
        failed |= "error" in outcome
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
