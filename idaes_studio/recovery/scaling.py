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
"""Fill scaling gaps and reject changes that damage conditioning."""

from math import isfinite

from idaes.core import PhaseType, StateBlockData
from idaes.core.scaling import (
    AutoScaler,
    CustomScalerBase,
    get_scaling_factor,
    set_scaling_factor,
)
from idaes.core.scaling.util import jacobian_cond
from pyomo.common.collections import ComponentSet
from pyomo.contrib.pynumero.asl import AmplInterface
from pyomo.environ import Block, Constraint, Suffix, Var

from idaes_studio.adapters.pipeline import (
    SCALING_LIMITS,
    _component,
    _units,
    supports_mixed_jacobian_scaling,
)
from idaes_studio.databank.epcsaft_store import (
    adjusted_factors,
    evaluation_error,
    uses_engine,
)
from idaes_studio.kernel.checkpoint import capture_checkpoint, restore_checkpoint
from idaes_studio.kernel.own_scaling import drop_own_scaling, own_scaling

from .contracts import HazardItem, ScalingTelemetry, SkipItem
from .verify import free_variables


def _vapor_only(unit):
    packages = set()
    for block in (unit, getattr(unit, "control_volume", None)):
        pp = getattr(getattr(block, "config", None), "property_package", None)
        if hasattr(pp, "get_component"):
            packages.add(pp)
    packages.update(
        b.params
        for b in unit.component_data_objects(Block)
        if isinstance(b, StateBlockData)
    )
    count = 0
    for pp in packages:
        # Non-modular packages such as BTX implement VLE without per-component forms.
        configs = [pp.get_component(j).config for j in pp.component_list]
        if not any(getattr(c, "phase_equilibrium_form", None) for c in configs):
            continue
        missing = set()
        for j, pair in (getattr(pp, "phase_equilibrium_list", None) or {}).values():
            forms = getattr(pp.get_component(j).config, "phase_equilibrium_form", None)
            if not forms or not forms.get(tuple(pair)):
                missing.add(j)
        # IDAES can omit vapor-only components (or the whole single-phase
        # package) from the equilibrium list while retaining VLE forms on peers.
        for j, config in zip(pp.component_list, configs):
            if getattr(config, "valid_phase_types", None) == [
                PhaseType.vaporPhase
            ] and not getattr(config, "phase_equilibrium_form", None):
                missing.add(j)
        count += len(missing)
    return count


def _has_scaling(block):
    return any(
        s.local_name == "scaling_factor" and len(s)
        for s in block.component_objects(Suffix)
    )


def _ready(block):
    return (
        AmplInterface.available()
        and all(
            v.value is not None for v in block.component_data_objects(Var, active=True)
        )
        and evaluation_error(block, derivatives=True) is None
    )


# Variables below the zero tolerance get no factor of their own.
_LIMITS = dict(
    zero_tolerance=1e-8,
    min_variable_scaling_factor=1e-8,
    max_variable_scaling_factor=1e8,
    min_constraint_scaling_factor=1e-8,
    max_constraint_scaling_factor=1e8,
)


def _unscaled_tiny(targets, limit):
    return ComponentSet(
        v
        for block in targets
        for v in free_variables(block)
        if (v.value is None or abs(v.value) < limit) and get_scaling_factor(v) is None
    )


def _scale_target(block, info, limits=_LIMITS):
    auto = AutoScaler(overwrite=False, **limits)
    auto.scale_variables_by_magnitude(block)
    constraints = list(block.component_data_objects(Constraint, active=True))
    if not constraints:
        return
    if not _ready(block):
        info.hazards.append(
            HazardItem(
                code="jacobian_unavailable",
                message="A derivative library, a starting value or a property value is missing.",
            )
        )
        return
    inequalities = [c for c in constraints if not c.equality]
    if not inequalities or supports_mixed_jacobian_scaling():
        auto.scale_constraints_by_jacobian_norm(block)
        return
    if len(inequalities) < len(constraints):
        info.hazards.append(
            HazardItem(
                code="mixed_inequality_jacobian",
                count=len(inequalities),
                message="Scaled inequalities separately to preserve equation order.",
            )
        )
    try:
        for c in inequalities:
            c.deactivate()
        if len(inequalities) < len(constraints):
            auto.scale_constraints_by_jacobian_norm(block)
    finally:
        for c in inequalities:
            c.activate()
    for c in inequalities:
        CustomScalerBase().scale_constraint_by_nominal_value(c, overwrite=False)


def _condition(m, scaled, info):
    try:
        return float(jacobian_cond(m, scaled=scaled))
    except (ArithmeticError, RuntimeError, ValueError) as exc:
        info.hazards.append(HazardItem(code="jacobian_unavailable", message=str(exc)))
        return None


def apply_guarded_scaling(
    m, rt, *, units=(), hooks=None, use_hooks=True, size_limit=20000
):
    before = capture_checkpoint(m)
    if not units:
        # Factors from an earlier run fit its starting point, not this one.
        drop_own_scaling(m)
    legacy = _has_scaling(m)
    info = ScalingTelemetry(mechanism="legacy_present" if legacy else "auto_only")
    large = sum(1 for _ in free_variables(m)) > size_limit
    if large:
        info.hazards.append(
            HazardItem(code="jacobian_unavailable", message="Model too large.")
        )
    elif (
        _ready(m)
        and next(m.component_data_objects(Constraint, active=True), None) is not None
    ):
        info.condition_before = _condition(m, legacy, info)
    hook = getattr(hooks, "custom_scaling", None)
    if hook and use_hooks and not units:
        # A project hook may use overwrite=True internally. Its new entries
        # can fill gaps, but it cannot replace a user's existing factors.
        existing = [
            (suffix, list(suffix.items()))
            for suffix in m.component_objects(Suffix)
            if suffix.local_name == "scaling_factor" and len(suffix)
        ]
        hook(m)
        for suffix, items in existing:
            for component, factor in items:
                suffix[component] = factor
        if _has_scaling(m):
            info.mechanism = "legacy_present"
    selected = [_component(m, name) for name in units] if units else _units(m)
    targets = selected if units else [m]
    with own_scaling(m), adjusted_factors(m):
        _fill_gaps(selected, targets, info, uses_engine(m))
    if info.condition_before is not None:
        after = info.condition_after = _condition(m, True, info)
        if after is not None and (
            not isfinite(after) or after > 10 * info.condition_before
        ):
            restore_checkpoint(m, before)
            info.reverted = True
            info.hazards.append(
                HazardItem(
                    code="condition_worsened",
                    message="Restored the previous scaling because conditioning worsened.",
                )
            )
    return info


def _fill_gaps(selected, targets, info, engine):
    limits, zero = (SCALING_LIMITS, 1e-12) if engine else (_LIMITS, 1e-8)
    # A unit scaler can supply a suitable factor for a zero start (e.g. heater
    # duty). Keep that factor and still report the starting-value hazard.
    tiny = _unscaled_tiny(targets, zero)
    for unit in selected:
        uid = unit.name.removeprefix("fs.")
        count = _vapor_only(unit)
        if count:
            reason = "Vapor-only components have no phase equilibrium form."
            info.hazards.append(
                HazardItem(
                    code="vapor_only_phase_equilibrium",
                    unit_id=uid,
                    count=count,
                    message=reason,
                )
            )
            info.units_skipped.append(
                SkipItem(
                    unit_id=uid,
                    reason_code="vapor_only_phase_equilibrium",
                    message=reason,
                )
            )
        elif _has_scaling(unit):
            info.units_skipped.append(
                SkipItem(
                    unit_id=uid,
                    reason_code="legacy_present",
                    message="Kept the existing factors.",
                )
            )
        elif getattr(unit, "default_scaler", None):
            try:
                unit.default_scaler(overwrite=False).scale_model(unit)
            except (TypeError, KeyError, AttributeError, ValueError) as exc:
                info.units_skipped.append(
                    SkipItem(
                        unit_id=uid,
                        reason_code="scaler_error",
                        message=f"{type(exc).__name__}: {exc}",
                    )
                )
            else:
                info.units_scaled.append(uid)
                if info.mechanism == "auto_only":
                    info.mechanism = "custom_scaler"
    for v in _unscaled_tiny(targets, zero):
        tiny.add(v)
        factor = 1.0
        if all(x and isfinite(x) for x in v.bounds):
            factor = 1 / max(abs(x) for x in v.bounds)
        set_scaling_factor(v, min(1e8, max(1e-8, factor)))
    if tiny:
        info.hazards.append(
            HazardItem(
                code="tiny_reference_value",
                count=len(tiny),
                message="Scaled missing or tiny starting values using unit factors or bounds.",
            )
        )
    for block in targets:
        _scale_target(block, info, limits)
        info.variables_scaled += sum(
            get_scaling_factor(v) is not None for v in block.component_data_objects(Var)
        )
        info.constraints_scaled += sum(
            get_scaling_factor(c) is not None
            for c in block.component_data_objects(Constraint, active=True)
        )
