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
"""Resolve declarative configuration without calling objects supplied by YAML."""

from copy import deepcopy
from importlib import import_module
from keyword import iskeyword
from math import isfinite
from types import ModuleType

from .hooks_contract import load_custom_module
from .units_parse import parse_units


class WorkspaceSecurityError(ValueError):
    """The document requested a reference outside the permitted namespaces."""


def split_ref(ref: str) -> tuple[str, str]:
    """Accept module:qualname and dotted module.attribute references."""
    if isinstance(ref, str):
        module, _, attr = ref.partition(":") if ":" in ref else ref.rpartition(".")
        parts = [*module.split("."), *attr.split(".")]
        if (
            (
                module == "custom"
                or module.startswith(("custom.", "idaes."))
                or module == "pyomo.environ"
            )
            and all(
                part.isascii()
                and part.isidentifier()
                and not part.startswith("_")
                and not iskeyword(part)
                for part in parts
            )
            and module.split(".")[:2] != ["idaes", "studio"]
        ):
            return module, attr
    raise WorkspaceSecurityError(f"Disallowed workspace reference {ref!r}")


def _checked_ref(obj):
    # A permitted module may itself import os, sys or other foreign modules.
    if isinstance(obj, ModuleType):
        origin = obj.__name__
    elif callable(obj):
        origin = getattr(obj, "__module__", None)
    else:
        origin = None
    if (
        origin
        and not origin.startswith(("idaes.", "pyomo.", "custom."))
        and origin != "custom"
    ):
        raise ValueError(f"Disallowed reference to {origin}")
    return deepcopy(obj) if isinstance(obj, dict) else obj


def resolve_ref(ref: str, project_dir=None):
    if ref == "distillation:TrayColumn":
        from ..distillation.model import StudioTrayColumn

        return StudioTrayColumn
    module, attr = split_ref(ref)
    if project_dir is not None and module.split(".")[0] == "custom":
        obj = load_custom_module(module, project_dir)
    else:
        obj = import_module(module)
    for name in attr.split("."):
        obj = _checked_ref(getattr(obj, name))
    return obj


def _merge(base, overrides):
    if not isinstance(base, dict):
        raise ValueError("$override requires a dictionary reference")
    result = base.copy()
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            value = _merge(base[key], value)
        result[key] = value
    return result


def directive(value: dict) -> str | None:
    """Validate closed directive forms before runtime resolution or export."""
    if not any(key.startswith("$") for key in value):
        return None
    if set(value) == {"$units"}:
        return "$units"
    if set(value) == {"$q"}:
        q = value["$q"]
        if (
            isinstance(q, list)
            and len(q) == 2
            and type(q[0]) in (int, float)
            and isfinite(q[0])
        ):
            return "$q"
    if set(value) == {"$databank"} and isinstance(value["$databank"], dict):
        return "$databank"
    if (
        set(value) in ({"$ref"}, {"$ref", "$override"})
        and isinstance(value["$ref"], str)
        and isinstance(value.get("$override", {}), dict)
    ):
        return "$ref"
    raise ValueError(f"Malformed workspace directive {value!r}")


def resolve_config(config, project_dir=None, *, bindings=None):
    """Resolve JSON recursively. A local $ref must name an explicit binding.

    Quantities become (number, Pyomo units) pairs used by modular properties.
    Imported dictionaries are copied before applying any nested overrides.
    """

    def visit(value):
        if isinstance(value, list):
            return [visit(item) for item in value]
        if not isinstance(value, dict):
            return value
        tag = directive(value)
        if tag == "$units":
            return parse_units(value[tag])
        if tag == "$q":
            number, units = value[tag]
            return number, parse_units(units)
        if tag == "$databank":
            from pydantic import ValidationError

            from ..databank.expand import materialize_config

            try:
                return materialize_config(value[tag])
            except ValidationError as exc:
                raise ValueError(str(exc)) from exc
        if tag == "$ref":
            ref = value[tag]
            if bindings is not None and ref in bindings:
                obj = bindings[ref]
            else:
                obj = resolve_ref(ref, project_dir)
            if "$override" in value:
                obj = _merge(obj, visit(value["$override"]))
            return obj
        return {key: visit(item) for key, item in value.items()}

    return visit(config)
