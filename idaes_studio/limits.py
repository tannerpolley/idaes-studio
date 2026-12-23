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
"""Shared fixed-input limit validation and formatting without Pyomo imports."""

from dataclasses import dataclass
from math import isclose, isfinite
from typing import Literal

FIXED_OUT_OF_BOUNDS_CODE = "fixed_out_of_bounds"

# IDAES derives pressure, power, and specific/molar enthalpy from base units.
_UNIT_NAMES = {
    "": "",
    "None": "",
    "dimensionless": "",
    "1": "",
    "kg/m/s**2": " Pa",
    "kg/(m*s**2)": " Pa",
    "kg*m**2/s**3": " W",
    "kg*m**2/mol/s**2": " J/mol",
    "kg*m**2/(mol*s**2)": " J/mol",
    "kg*m**2/s**2/kg": " J/kg",
    "m**2/s**2": " J/kg",
}


@dataclass(frozen=True)
class FixedLimitViolation:
    value: float
    side: Literal["below", "above"]
    kind: Literal["lower", "upper"]
    limit: float
    lower: float | None
    upper: float | None


def fixed_limit_violation(
    value, lower, upper, *, rel_tol=1e-12
) -> FixedLimitViolation | None:
    """Return a violation when a finite fixed value lies outside finite bounds."""
    if value is None or not isfinite(value):
        return None
    lb = float(lower) if lower is not None and isfinite(lower) else None
    ub = float(upper) if upper is not None and isfinite(upper) else None
    val = float(value)
    if lb is not None and val < lb:
        side, kind, limit = "below", "lower", lb
    elif ub is not None and val > ub:
        side, kind, limit = "above", "upper", ub
    else:
        return None
    if isclose(val, limit, rel_tol=rel_tol):
        return None
    return FixedLimitViolation(
        value=val,
        side=side,
        kind=kind,
        limit=limit,
        lower=lb,
        upper=ub,
    )


def format_limit_unit(units) -> str:
    """Format a Pyomo or serialized unit string as a human-readable suffix."""
    if units is None:
        return ""
    key = "".join(str(units).split())
    if key in _UNIT_NAMES:
        return _UNIT_NAMES[key]
    formatted = key.replace("**2", "²").replace("**3", "³").replace("*", "·")
    return f" {formatted}"


def format_limit_warning(
    name: str, violation: FixedLimitViolation, units
) -> str:
    """Format a fixed-input limit violation message."""
    u = format_limit_unit(units)
    return (
        f"{name} is fixed at {violation.value:.12g}{u}, "
        f"{violation.side} its {violation.kind} limit of {violation.limit:.12g}{u}."
    )
