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

from . import catalog, preview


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
    data = asdict(recipe)
    # Presentation changes do not change the model or its solved values.
    data.pop("category", None)
    data.pop("objective_units", None)
    if not recipe.solver_options:
        del data["solver_options"]
    return sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _versions(recipe):
    import idaes

    versions = {"idaes": idaes.__version__, "pyomo": version("pyomo")}
    if recipe.package == "epcsaft":
        # Different Engine builds share a version number.
        from idaes_studio.databank.epcsaft_store import engine_identity

        versions["epcsaft"] = engine_identity()
        versions["epcsaft-pse"] = version("epcsaft-pse")
    elif recipe.package != "idaes":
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


def read_preview_path(id: str) -> Path | None:
    path = cache_dir(id) / "preview.svg"
    return path if path.is_file() else None


def read_canvas(id):
    return _read(cache_dir(id) / "canvas.json")


def write_canvas(id, canvas):
    from idaes_studio.workspace import atomic_write_text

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


def _publish(recipe, meta, values, preview=None):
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
        if preview is None and (existing := read_preview_path(recipe.id)):
            preview = existing.read_text(encoding="utf-8")
        if preview is not None:
            (entry / "preview.svg").write_text(preview, encoding="utf-8")
        previous = Path(tmp) / "previous"
        if root.exists():
            os.replace(root, previous)
        try:
            os.replace(entry, root)
        except BaseException:
            if previous.exists():
                os.replace(previous, root)
            raise


def _package_label(package):
    name = package["type_id"].lower()
    pkg_name = package.get("name", "").lower()
    comps = {c.lower() for c in package.get("components", ())}
    eos = {phase.get("eos") for phase in package.get("phases", ())}
    if package.get("provenance"):
        return "ePC-SAFT"
    if "peng_robinson" in eos:
        return "Peng–Robinson"
    if "soave_redlich_kwong" in eos:
        return "Soave–Redlich–Kwong"
    if "btx" in name and "ideal" in eos:
        return "Ideal Vapor–Liquid (BTX)"
    if "iapws95" in name:
        return "Steam Tables (IAPWS-95)"
    if (
        "fluegas" in name
        or "flue_gas" in name
        or {"n2", "o2", "co2", "h2o"}.issubset(comps)
    ):
        return "Flue Gas"
    if "adm1" in name or "s_su" in comps:
        return "Anaerobic Digestion (ADM1)"
    if {"s_ch4", "s_co2"}.issubset(comps):
        return "Biogas"
    if "asm2d" in name or "x_pao" in comps:
        return "Activated Sludge (ASM2d)"
    if "asm1" in name or "x_bh" in comps:
        return "Activated Sludge (ASM1)"
    if "seawater" in name or "tds" in comps:
        return "Seawater"
    if "nacl" in name or comps == {"h2o", "nacl"}:
        return "NaCl Brine"
    if "mcas" in name or any("_" in c and ("+" in c or "-" in c) for c in comps):
        return "Multi-Component Aqueous"
    if "organic" in name or "kerosene" in comps or "dehpa" in comps:
        return "Organic Extractant"
    if "leach" in name or {"sc", "y", "la", "nd"}.issubset(comps):
        return "Rare Earth Leach Solution"
    if "coalrefuse" in name or "sc2o3" in comps:
        return "Rare Earth Ore Solids"
    if "nd2fe14b" in comps:
        return "Magnet Alloy Solids"
    if {"fe2o3", "fe3o4"}.issubset(comps):
        return "Oxygen Carrier Solids"
    if {"ch4", "co2", "h2o"}.issubset(comps):
        return "Combustion Gas"
    if {"li", "co", "cl"}.issubset(comps):
        return "Lithium–Cobalt Brine"
    if comps == {"h2"}:
        return "Hydrogen Gas"
    if comps == {"h2o"} or "water" in pkg_name:
        return "Pure Water"
    if "solute" in comps or "water" in name:
        return "Aqueous Solution"
    return "Process Fluid"


def _labels(manifest, recipe_id=""):
    labels = []
    for package in manifest["property_packages"]:
        label = _package_label(package)
        if label not in labels:
            labels.append(label)
    if not labels and recipe_id == "ngcc":
        labels = ["Steam Tables (IAPWS-95)", "Flue Gas", "Peng–Robinson"]
    return labels


def build_entry(recipe, timeout=900):
    from idaes_studio.contracts.kernel_msgs import KernelRequest
    from idaes_studio.kernel.session import KernelSession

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
                thermodynamics=_labels(call("manifest"), recipe.id),
            )
            if (
                result["status"] == "converged"
                and termination == "optimal"
                and view.dof == 0
                and math.isfinite(meta["max_residual"])
            ):
                preview_svg = preview.render(
                    view.topology, (read_canvas(recipe.id) or {}).get("positions")
                )
                _publish(recipe, meta, values, preview=preview_svg)
            else:
                meta["error"] = result.get("error") or "Unverified solution"
            return meta
        finally:
            session.close()


def _preview_entry(recipe):
    from idaes_studio.kernel.session import KernelSession

    with TemporaryDirectory() as tmp:
        catalog.stage(recipe, tmp)
        session = KernelSession(tmp)
        try:
            topology = session.projection.topology
            path = preview.write(
                cache_dir(recipe.id),
                topology,
                (read_canvas(recipe.id) or {}).get("positions"),
            )
            nodes, edges = preview.graph(topology)
            return f"{len(nodes)} nodes {len(edges)} edges {path.stat().st_size} bytes"
        finally:
            session.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--id", action="extend", nargs="+")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--timeout", type=float, default=900)
    parser.add_argument("--previews", action="store_true")
    parser.add_argument("ids", nargs="*")
    args = parser.parse_args()
    if args.ids and not args.previews:
        parser.error("positional IDs require --previews")
    recipes = {r.id: r for r in catalog.recipes()}
    failed = False
    if args.previews:
        selected = args.id or args.ids or [r.id for r in catalog.available()]
        for id in selected:
            try:
                if id not in recipes or not metadata(recipes[id]):
                    print(id, "skipped (no valid cache)", flush=True)
                    failed = True
                    continue
                print(id, _preview_entry(recipes[id]), flush=True)
            except Exception as exc:
                print(id, "failed", exc, flush=True)
                failed = True
        return int(failed)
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
