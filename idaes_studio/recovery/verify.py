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
"""Independent residual, bound and flowsheet boundary checks."""

from math import inf, isfinite
from sys import float_info

from idaes.core.scaling import get_scaling_factor
from idaes.core.scaling.nominal_value_tools import NominalValueExtractionVisitor
from pyomo.environ import Constraint, Var, value

from idaes_studio.adapters.introspect import equation_values

from .contracts import Verification


def _rounding(c, visitor):
    """Bound the error of evaluating an equation from its largest current term."""
    try:
        terms = [abs(t) for t in visitor.walk_expression(c.expr)]
    except (ArithmeticError, ValueError, TypeError):
        return 0
    largest = max(terms, default=0)
    return 4 * float_info.epsilon * largest if isfinite(largest) else 0


def residuals(m, tol=inf):
    """Return scaled, raw and nominal-relative maxima and worst scaled equation.

    A scaled residual above tol does not count if it is only rounding error.
    """
    visitor = NominalValueExtractionVisitor()
    current = NominalValueExtractionVisitor(nominal_value_callback=value)
    scaled = raw = relative = 0.0
    worst = None
    violations = []
    for c in m.component_data_objects(Constraint, active=True):
        violation = equation_values(c)[-1]
        if violation is None:
            return None, None, None, c.name
        if not violation:
            continue
        magnitude = abs(get_scaling_factor(c, default=1) * violation)
        # A large factor can lift a rounding error above any tolerance.
        if magnitude > scaled and (
            magnitude < tol or violation > _rounding(c, current)
        ):
            scaled, worst = magnitude, c.name
        raw = max(raw, violation)
        violations.append((violation, c))
    # The denominator is at least one, so smaller raw violations cannot
    # improve the maximum. Avoid visiting large property trees unnecessarily.
    for violation, c in sorted(violations, key=lambda item: item[0], reverse=True):
        if violation <= relative:
            break
        try:
            terms = visitor.walk_expression(c.expr)
            nominal = max(1, *map(abs, terms))
        except (ArithmeticError, ValueError, TypeError):
            # A nominal point can be outside a property's domain. In that case
            # require the absolute tolerance instead of weakening the check.
            nominal = 1
        relative = max(relative, violation / (nominal if isfinite(nominal) else 1))
    return scaled, raw, relative, worst


def is_solved(m, tol):
    """Whether every active equation holds within tol of its largest current term.

    Terms below one unit count as one, as in the solution checks.
    """
    visitor = NominalValueExtractionVisitor(nominal_value_callback=value)
    for c in m.component_data_objects(Constraint, active=True):
        violation = equation_values(c)[-1]
        if violation is None:
            return False
        if violation <= tol:
            continue
        try:
            largest = max(map(abs, visitor.walk_expression(c.expr)))
        except (ArithmeticError, ValueError, TypeError):
            return False
        if not violation <= tol * largest:
            return False
    return True


def free_variables(m):
    return (v for v in m.component_data_objects(Var, active=True) if not v.fixed)


def bound_violations(m):
    return sum(
        v.value is None
        or not isfinite(v.value)
        or (v.lb is not None and v.value < v.lb - 1e-8)
        or (v.ub is not None and v.value > v.ub + 1e-8)
        for v in free_variables(m)
    )


def verify(m, tol, *, restoration_failed=False, change=None, solve=None):
    if solve is not None:
        scaled, raw, relative, worst = (
            solve.max_scaled_residual,
            solve.max_unscaled_residual,
            solve.max_relative_residual,
            solve.worst_equation,
        )
    else:
        scaled, raw, relative, worst = residuals(m, tol)
    violations = bound_violations(m)
    return Verification(
        tol=tol,
        passed=scaled is not None
        and scaled < tol
        and relative < tol
        and not violations
        and not restoration_failed,
        max_scaled_residual=scaled,
        max_unscaled_residual=raw,
        max_relative_residual=relative,
        worst_equation=worst,
        bound_violations=violations,
        tight_tol_max_rel_change=change,
    )


def boundary_closure(inputs, outputs, duties=(), *, molecular_weights=None):
    """Relative mass and energy imbalance for molar states, with signed Q and W."""

    def mass(b):
        def mw(j):
            if molecular_weights is not None:
                return molecular_weights[j]
            if hasattr(b.params, "mw_comp"):
                return b.params.mw_comp[j]
            return b.params.get_component(j).mw

        return sum(
            value(b.get_material_flow_terms(p, j) * mw(j))
            for p, j in b.phase_component_set
        )

    def enthalpy(b):
        return sum(value(b.get_enthalpy_flow_terms(p)) for p in b.phase_list)

    mass_in = sum(map(mass, inputs))
    energy_in = list(map(enthalpy, inputs))
    return (
        abs(mass_in - sum(map(mass, outputs))) / mass_in,
        abs(sum(energy_in) + sum(map(value, duties)) - sum(map(enthalpy, outputs)))
        / max(1, sum(map(abs, energy_in))),
    )
