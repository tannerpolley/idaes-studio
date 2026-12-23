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
"""Discover process blocks without importing models or executing project code."""

import ast
from collections.abc import Mapping
from functools import lru_cache
from importlib import import_module
from pathlib import Path

import idaes
import yaml

from idaes_studio.contracts.mcp_io import CatalogEntry, CatalogSearchOutput

_IDAES = Path(idaes.__file__).parent
_ROOTS = ("models/unit_models", "models_extra", "models/properties")
_BASES = {
    "UnitModelBlockData": "unit",
    "PhysicalParameterBlock": "property",
    "ReactionParameterBlock": "reaction",
}


@lru_cache(maxsize=1)
def _icons():
    path = Path(__file__).parents[1] / "icon_map.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _metadata(body):
    for node in body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(getattr(t, "id", None) == "STUDIO_META" for t in targets):
                try:
                    meta = ast.literal_eval(node.value)
                except (ValueError, TypeError):
                    continue
                if isinstance(meta, dict):
                    return meta
    return {}


def _declarations(path, module):
    tree = ast.parse(path.read_bytes(), filename=str(path))
    meta = _metadata(tree.body)
    aliases = {
        alias.asname: alias.name
        for node in tree.body
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
        if alias.asname
    }

    def symbol(node):
        name = ast.unparse(node).split(".")[-1]
        return aliases.get(name, name)

    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        bases = [symbol(base) for base in node.bases]
        for dec in node.decorator_list:
            if (
                isinstance(dec, ast.Call)
                and symbol(dec.func) == "declare_process_block_class"
                and dec.args
                and isinstance(dec.args[0], ast.Constant)
            ):
                name = dec.args[0].value
                info = _metadata(node.body) or meta.get(name, meta)
                if not isinstance(info, dict):
                    info = {}
                yield module, node.name, bases, name, ast.get_docstring(node), info


@lru_cache(maxsize=1)
def _builtin_declarations():
    return tuple(
        item
        for root in _ROOTS
        for path in sorted((_IDAES / root).rglob("*.py"))
        if "tests" not in path.parts and path.name != "__init__.py"
        for item in _declarations(
            path, ".".join(path.relative_to(_IDAES.parent).with_suffix("").parts)
        )
    )


@lru_cache(maxsize=8)
def _discover(custom_files):
    declarations = list(_builtin_declarations())
    for path, _, _ in custom_files:
        declarations.extend(_declarations(path, f"custom.{path.stem}"))
    # Resolve inherited process blocks (e.g. TurbineData -> PressureChangerData).
    kinds = _BASES.copy()
    while True:
        size = len(kinds)
        for _, data, bases, *_ in declarations:
            for base in bases:
                if base in kinds:
                    kinds[data] = kinds[base]
                    break
        if len(kinds) == size:
            break
    entries = []
    for module, data, bases, name, doc, meta in declarations:
        kind = next((kinds[b] for b in bases if b in kinds), None)
        if not kind:
            continue
        type_id = f"{module}:{name}"
        icon = _icons()["units"].get(type_id, _icons()["fallback"])
        entries.append(
            CatalogEntry(
                type_id=type_id,
                kind=kind,
                name=name,
                description=meta.get("description") or (doc or "").partition("\n")[0],
                icon=meta.get("icon", icon["icon"]) if kind == "unit" else None,
                config={"studio_meta": meta} if meta else {},
            )
        )
    return tuple(entries)


def mapped_outlets(unit):
    """Return the outlet names assigned to phases in a constructed unit's config."""
    mapping = getattr(getattr(unit, "config", None), "phase_outlet_map", None)
    return list(mapping.values()) if isinstance(mapping, Mapping) else []


def _direction(name, config, mapped=()):
    if name in (config.get("inlet_list") or []):
        return "in"
    if name in (config.get("outlet_list") or []) or name in mapped:
        return "out"
    if "inlet" in name or name in ("feed", "in"):
        return "in"
    if "outlet" in name or name in (
        "permeate",
        "retentate",
        "out",
        "distillate",
        "bottoms",
    ):
        return "out"
    return "unknown"


def _dry_build(entry, config):
    from pyomo.environ import ConcreteModel
    from pyomo.network import Port
    from idaes.core import FlowsheetBlock
    from idaes.models.properties.interrogator import PropertyInterrogatorBlock

    module, name = entry.type_id.split(":")
    try:
        cls = getattr(import_module(module), name)
        model = ConcreteModel()
        model.fs = fs = FlowsheetBlock(dynamic=False)
        fs.properties = PropertyInterrogatorBlock()
        # Covers nested sides of heat exchangers as well as single-package units.
        fs.config.default_property_package = fs.properties
        fs.unit = cls(**config)
        entry.ports = [
            p.local_name
            for p in fs.unit.component_data_objects(Port, descend_into=False)
        ]
        entry.required_properties = fs.properties.list_required_properties()
        hints = entry.config.get("studio_meta", {}).get("port_directions", {})
        mapped = mapped_outlets(fs.unit)
        directions = {
            p: hints.get(p, _direction(p, config, mapped)) for p in entry.ports
        }
        entry.config["port_directions"] = directions
        art = _icons()["units"].get(entry.type_id, _icons()["fallback"])
        entry.config["port_anchors"] = {
            p: art["anchors"].get(p, {"in": "left", "out": "right"}.get(direction))
            for p, direction in directions.items()
        }
        for p in mapped:
            # Artwork anchors go by name, so an outlet called "feed" lands on the left.
            if (
                directions.get(p) == "out"
                and entry.config["port_anchors"].get(p) == "left"
            ):
                entry.config["port_anchors"][p] = "right"
        entry.config["options"] = list(fs.unit.config)
    except Exception as error:
        # Some units require a specific property package or configuration.
        entry.config["dry_build_error"] = f"{type(error).__name__}: {error}"


def catalog_search(
    query="", kind=None, detail="summary", config=None, limit=20, *, project_dir=None
):
    """Search declarations. Only explicit detail requests import matching units.

    A kernel with a project on sys.path can also interrogate custom units.
    S0 carries directions and construction diagnostics in CatalogEntry.config.
    """
    custom = []
    if project_dir is not None:
        for path in sorted((Path(project_dir) / "custom").glob("*.py")):
            stat = path.stat()
            custom.append((path, stat.st_mtime_ns, stat.st_size))
    query = query.casefold()
    matches = [
        e
        for e in _discover(tuple(custom))
        if (kind is None or e.kind == kind)
        and (query in e.type_id.casefold() or query in e.description.casefold())
    ]
    matches.sort(key=lambda e: (e.name.casefold() != query, e.name, e.type_id))
    entries = [e.model_copy(deep=True) for e in matches[:limit]]
    if detail in ("ports", "full"):
        for entry in entries:
            if entry.kind == "unit":
                _dry_build(entry, config or {})
    return CatalogSearchOutput(entries=entries, total=len(matches))
