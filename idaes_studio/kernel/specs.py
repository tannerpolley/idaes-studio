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
"""Ordered workspace overrides and reversible optimization-mode changes."""

from dataclasses import dataclass, field
from math import isclose

import pyomo.environ as pyo
from pyomo.core.base.block import BlockData
from pyomo.core.base.componentuid import ComponentUID
from pyomo.core.base.indexed_component import IndexedComponent, normalize_index
from pyomo.core.expr.numvalue import NumericValue

from idaes.core.scaling import (
    del_scaling_factor,
    get_scaling_factor,
    set_scaling_factor,
)
from idaes_studio.workspace import parse_units


def find_target(model, path):
    obj = model.fs.find_component(path.removeprefix("fs."))
    if obj is None or obj.is_indexed():
        raise ValueError(f"Expected a scalar component or explicit index at {path!r}")
    return obj


def _resolve_decision(model, path):
    """Name the variable a decision refers to, or say why there is none.

    find_target would build a missing state property, which changes the model.
    Only look up what a block already holds, including IDAES object references.
    """
    try:
        steps = ComponentUID(path.removeprefix("fs."))._cids
    except (AssertionError, LookupError, OSError, ValueError):
        return {"reason": "missing"}
    obj = model.fs
    for name, index in steps:
        if isinstance(obj, BlockData):
            found = obj.component(name) if name else None
            obj = vars(obj).get(name) if found is None else found
        else:
            obj = getattr(obj, name, None) if name else None
        if obj is None:
            return {"reason": "missing"}
        if index:
            if any(isinstance(i, slice) or i is Ellipsis for i in index):
                return {"reason": "ambiguous"}
            index = normalize_index(index)
            # Subscripting a sparse component can create the member.
            if not isinstance(obj, IndexedComponent) or index not in obj:
                return {"reason": "missing"}
            obj = obj[index]
    indexed = isinstance(obj, IndexedComponent) and obj.is_indexed()
    member = next(iter(obj.values()), None) if indexed else obj
    if not isinstance(member, NumericValue) or not member.is_variable_type():
        return {"reason": "not_variable"}
    if indexed:
        return {"reason": "ambiguous"}
    return {"name": obj.name}


def decision_targets(model):
    """Map each decision, as spelled in the document, to its model variable."""
    overrides = getattr(model, "_studio_overrides", None)
    if overrides is None:
        return {}
    return {path: _resolve_decision(model, path) for path in overrides.decisions}


def _number(obj, value, units):
    if units is None or value is None:
        return value
    return pyo.units.convert_value(
        value, from_units=parse_units(units), to_units=pyo.units.get_units(obj)
    )


def assigned_bounds(var):
    """Read bounds as assigned, for which Pyomo has no public accessor.

    v.lower and v.upper also fold in the domain, and setlb and setub reject the
    resulting max/min because its units cannot be found. Evaluated bounds would
    freeze mutable Params.
    """
    return var._lb, var._ub


def restore_bounds(var, bounds):
    var._lb, var._ub = bounds


@dataclass
class _Overrides:
    # Only fields actually overridden by Studio have a saved default.
    defaults: dict = field(default_factory=dict)
    inequalities: list = field(default_factory=list)
    objective: bool = False
    dual: bool = False
    hook_expr: object = None
    # Decisions as spelled in the document, in either mode.
    decisions: tuple = ()
    # Limit violations that kept custom_scaling from running when the model was built.
    unscaled: list = field(default_factory=list)


def _variable(model, name):
    obj = find_target(model, name)
    if not obj.is_variable_type():
        raise ValueError(f"Expected a variable at {name!r}")
    return obj


def _restore(model, state):
    for name in state.inequalities:
        model.fs.del_component(name)
    if state.objective:
        model.del_component("objective")
    if state.dual:
        model.del_component("dual")
    for (path, kind), old in state.defaults.items():
        obj = find_target(model, path)
        if kind == "scale":
            if old is None:
                del_scaling_factor(obj)
            else:
                set_scaling_factor(obj, old, overwrite=True)
        elif kind == "bounds":
            restore_bounds(obj, old)
        elif old[0]:
            obj.fix(old[1])
        else:
            obj.unfix()


def apply_specs(model, doc, *, initial=False, changed_values=None):
    """Reapply declarative overrides without resetting unrelated solved values."""
    old = getattr(model, "_studio_overrides", _Overrides())
    # A bounds-only edit must not reset a solved decision to its starting guess.
    free = {}
    if changed_values is not None:
        for path, kind in old.defaults:
            if kind == "fixed" and path.removeprefix("fs.") not in changed_values:
                obj = find_target(model, path)
                if not obj.fixed:
                    free[path] = obj.value
    _restore(model, old)
    state = _Overrides(
        hook_expr=old.hook_expr,
        unscaled=old.unscaled,
        decisions=tuple(doc.optimization.decisions),
    )
    model._studio_overrides = state
    for spec in doc.specs:
        if spec.op == "scale_spec":
            obj = find_target(model, spec.target)
            state.defaults.setdefault((obj.name, "scale"), get_scaling_factor(obj))
            set_scaling_factor(obj, spec.factor, overwrite=True)
            continue
        obj = _variable(model, spec.target)
        if spec.op == "set_bounds":
            state.defaults.setdefault((obj.name, "bounds"), assigned_bounds(obj))
            obj.setlb(_number(obj, spec.lb, spec.units))
            obj.setub(_number(obj, spec.ub, spec.units))
        else:
            state.defaults.setdefault((obj.name, "fixed"), (obj.fixed, obj.value))
            if spec.op == "set_spec":
                obj.set_value(_number(obj, spec.value, spec.units))
                if spec.fixed:
                    obj.fix()
                    continue
            obj.unfix()

    hooks = getattr(model, "_studio_hooks", None)
    # A hook may evaluate the whole model, which Pyomo refuses while a variable is
    # fixed outside its limits. Open the project without scaling then. The session
    # rebuilds an unscaled model on the next edit, and no solver accepts it.
    if initial and hooks and hooks.custom_scaling:
        state.unscaled = limit_warnings(model, doc)
        if not state.unscaled:
            model._studio_tracker.run(model, hooks.custom_scaling)
    if doc.mode == "optimize":
        _optimize(model, doc.optimization, hooks, state)
    for path, value in free.items():
        obj = find_target(model, path)
        if not obj.fixed:
            obj.set_value(value)


def _optimize(model, opt, hooks, state):
    if model.component("dual") is None:
        model.dual = pyo.Suffix(direction=pyo.Suffix.IMPORT)
        state.dual = True
    for name in opt.decisions:
        obj = _variable(model, name)
        state.defaults.setdefault((obj.name, "fixed"), (obj.fixed, obj.value))
        obj.unfix()
    for item in opt.inequalities:
        obj = find_target(model, item.target)
        rhs = _number(obj, item.value, item.units)
        expr = obj <= rhs if item.sense == "<=" else obj >= rhs
        model.fs.add_component(item.name, pyo.Constraint(expr=expr))
        state.inequalities.append(item.name)
    if opt.objective and opt.objective.target:
        expr = find_target(model, opt.objective.target)
    elif hooks and hooks.objective:
        if state.hook_expr is None:
            state.hook_expr = model._studio_tracker.run(model, hooks.objective)
        expr = state.hook_expr
    else:
        raise ValueError("Optimization requires an objective target or hooks.objective")
    sense = opt.objective.sense if opt.objective else "minimize"
    model.add_component(
        "objective", pyo.Objective(expr=expr, sense=getattr(pyo, sense))
    )
    state.objective = True


# IDAES derives pressure, duty and molar enthalpy from base units.
_UNIT_NAMES = {
    "None": "",
    "dimensionless": "",
    "kg/m/s**2": " Pa",
    "kg*m**2/s**3": " W",
    "kg*m**2/mol/s**2": " J/mol",
}


def limit_warnings(model, doc):
    """Describe each specified variable that is fixed outside its bounds or domain."""
    targets = {}
    for spec in doc.specs:
        if spec.op in ("set_spec", "set_bounds"):
            obj = _variable(model, spec.target)
            targets[obj.name] = obj
    warnings = []
    for name, obj in targets.items():
        if not obj.fixed or obj.value is None:
            continue
        lower, upper = obj.bounds
        if lower is not None and obj.value < lower:
            side, kind, limit = "below", "lower", lower
        elif upper is not None and obj.value > upper:
            side, kind, limit = "above", "upper", upper
        else:
            continue
        if isclose(obj.value, limit, rel_tol=1e-12):
            continue
        units = str(obj.get_units())
        units = _UNIT_NAMES.get(units, f" {units}")
        warnings.append(
            f"{name} is fixed at {obj.value:.12g}{units}, "
            f"{side} its {kind} limit of {limit:.12g}{units}."
        )
    return warnings


def scaling_refusal(model):
    """Say why a model that custom_scaling has not reached must not be solved."""
    overrides = getattr(model, "_studio_overrides", None)
    if overrides and overrides.unscaled:
        return (
            " ".join(overrides.unscaled)
            + " The model cannot be scaled or solved until this is corrected."
        )


def detect_spec_drift(model, doc):
    """Compare final fixed values, flags, bounds and scales, respecting later edits."""
    expected = {}
    for spec in doc.specs:
        path = spec.target.removeprefix("fs.")
        fields = expected.setdefault(path, {})
        obj = model.fs.find_component(path)
        if obj is None:
            continue
        if spec.op == "scale_spec":
            fields["scaling_factor"] = spec.factor
        elif spec.op == "set_bounds":
            for key in ("lb", "ub"):
                limit = _number(obj, getattr(spec, key), spec.units)
                # Pyomo reports the intersection with the variable domain.
                lower, upper = obj.domain.bounds()
                domain = lower if key == "lb" else upper
                if domain is not None:
                    choose = max if key == "lb" else min
                    limit = domain if limit is None else choose(domain, limit)
                fields[key] = limit
        else:
            fields["fixed"] = spec.op == "set_spec" and spec.fixed
            if fields["fixed"]:
                fields["value"] = _number(obj, spec.value, spec.units)
            else:
                fields.pop("value", None)
    if doc.mode == "optimize":
        for name in doc.optimization.decisions:
            fields = expected.setdefault(name.removeprefix("fs."), {})
            fields.update(fixed=False)
            fields.pop("value", None)
    drift = []
    for path, fields in expected.items():
        obj = model.fs.find_component(path)
        if obj is None:
            drift.append(dict(target=path, missing=True))
            continue
        for key, wanted in fields.items():
            actual = (
                get_scaling_factor(obj)
                if key == "scaling_factor"
                else getattr(obj, key)
            )
            if actual == wanted or (
                actual is not None
                and wanted is not None
                and isclose(actual, wanted, rel_tol=1e-12)
            ):
                continue
            drift.append(
                dict(target=obj.name, field=key, expected=wanted, actual=actual)
            )
    return drift
