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
"""Physical checks shared by the detached engine and standalone script."""

from collections import defaultdict
from math import fsum, isfinite

import pyomo.environ as pyo
from pyomo.environ import units as u
from pyomo.network import Arc
from pyomo.util.check_units import assert_units_consistent
from idaes.core import ControlVolume0DBlock, UnitModelBlockData
from idaes.models.control.controller import PIDController
from idaes.models.unit_models import Feed, Product
from idaes.core.util.model_statistics import degrees_of_freedom

from ..recovery.verify import bound_violations, residuals


def outside(value, lower, upper):
    return (
        value is None
        or not isfinite(value)
        or (lower is not None and value < lower - 1e-8 * max(1, abs(lower)))
        or (upper is not None and value > upper + 1e-8 * max(1, abs(upper)))
    )


def model_checks(m):
    assert_units_consistent(m)
    _, raw, relative, worst = residuals(m)
    # Recovery screens free variables with an absolute tolerance. Refine any
    # hits using the physical bound scale, and always inspect fixed inputs.
    scan_free = bound_violations(m)
    bad = next(
        (
            v
            for v in m.component_data_objects(pyo.Var, active=True)
            if (v.fixed or scan_free) and outside(v.value, v.lb, v.ub)
        ),
        None,
    )
    checks = dict(
        units_ok=True,
        bounds_ok=bad is None,
        residuals_ok=relative is not None and relative <= 1e-7,
        max_raw_residual=raw,
        max_relative_residual=relative,
        worst_equation=worst,
    )
    errors = []
    if bad is not None:
        errors.append(f"{bad.name} = {bad.value} outside bounds {bad.bounds}")
    if not checks["residuals_ok"]:
        errors.append(
            f"{worst}, raw residual {raw}, nominal-relative maximum {relative}"
        )
    return checks, errors


def check_steady(m):
    dof = degrees_of_freedom(m)
    checks, errors = model_checks(m)
    if dof or errors:
        raise ValueError(f"Invalid steady seed, DOF {dof}: " + ", ".join(errors))
    return checks["max_relative_residual"]


def si(expr, units):
    return pyo.value(u.convert(expr, to_units=units))


def quadrature(time):
    """Integrate each nodal Lagrange basis over the reference element."""
    # The DAE equations use unrounded tau_points, not the display coordinates.
    nodes = time.get_discretization_info().get("tau_points", [0, 1])[1:]
    weights = []
    for node in nodes:
        coeff = [1.0]
        for other in nodes:
            if other != node:
                coeff = [
                    (a - b * other) / (node - other)
                    for a, b in zip([0] + coeff, coeff + [0])
                ]
        weights.append(fsum(c / (i + 1) for i, c in enumerate(coeff)))
    return weights


def supported_balance(unit, t0):
    cv = unit.component("control_volume")
    forbidden = (
        "work",
        "mass_transfer_term",
        "enthalpy_transfer",
        "reactions",
        "rate_reaction_extent",
        "equilibrium_reaction_extent",
        "inherent_reaction_extent",
        "phase_equilibrium_generation",
    )
    return (
        isinstance(cv, ControlVolume0DBlock)
        and all(unit.component(k) is not None for k in ("inlet", "outlet"))
        and all(
            cv.component(k) is not None
            for k in (
                "properties_in",
                "properties_out",
                "material_balances",
                "enthalpy_balances",
            )
        )
        and not any(cv.component(k) is not None for k in forbidden)
        and len(cv.properties_out[t0].phase_list) == 1
    )


def conservation(fs, plan):
    """Recompute signed SI fluxes independently of the model constraints."""
    times = list(fs.time)
    weights = quadrature(fs.time)
    seconds = u.convert_value(1, from_units=fs.time_units, to_units=u.s)
    vessels = {v["unit"] for v in plan["holdups"]}
    equipment = {}
    for unit in fs.component_data_objects(pyo.Block, descend_into=False):
        if not isinstance(unit, UnitModelBlockData) or isinstance(
            unit, (Feed, Product, PIDController)
        ):
            continue
        if not supported_balance(unit, times[0]):
            raise ValueError(f"Unsupported balance terms or phase at {unit.name}")
        equipment[unit.local_name] = unit
    internal = set()
    for arc in fs.component_data_objects(Arc):
        if all(port.parent_block().local_name in equipment for port in arc.ports):
            internal.update(id(port) for port in arc.ports)
    external = defaultdict(list)
    maxima = {"material": 0.0, "energy": 0.0}
    failures = {}

    def check(kind, location, terms):
        error = fsum(terms)
        maxima[kind] = max(maxima[kind], abs(error))
        scale = max(1, *map(abs, terms))
        if not isfinite(error) or abs(error) > 1e-7 * scale:
            failures.setdefault(
                kind,
                f"{location}: signed SI terms {terms}, imbalance {error}, scale {scale}",
            )

    for name, unit in equipment.items():
        cv = unit.control_volume
        dynamic = name in vessels
        phase = next(iter(cv.properties_out[times[0]].phase_list))
        for component in [None, *cv.properties_out[times[0]].component_list]:
            kind = "energy" if component is None else "material"
            label = f"{name}.{component or 'energy'}"
            inventory = []
            flux = []
            for t in times:
                src, dst = cv.properties_in[t], cv.properties_out[t]
                rate = 0.0
                if component is None:
                    incoming = si(src.get_enthalpy_flow_terms(phase), u.W)
                    outgoing = si(dst.get_enthalpy_flow_terms(phase), u.W)
                    duty = si(cv.heat[t], u.W) if hasattr(cv, "heat") else 0.0
                    if dynamic:
                        rate = si(cv.energy_accumulation[t, phase], u.W)
                        inventory.append(si(cv.energy_holdup[t, phase], u.J))
                else:
                    incoming = si(
                        src.get_material_flow_terms(phase, component), u.mol / u.s
                    )
                    outgoing = si(
                        dst.get_material_flow_terms(phase, component), u.mol / u.s
                    )
                    duty = 0.0
                    if dynamic:
                        rate = si(
                            cv.material_accumulation[t, phase, component], u.mol / u.s
                        )
                        inventory.append(
                            si(cv.material_holdup[t, phase, component], u.mol)
                        )
                check(kind, f"{label} at {t}", [incoming, -outgoing, duty, -rate])
                flux.append(fsum((incoming, -outgoing, duty)))
                boundary = external[kind, component, t]
                if id(unit.inlet) not in internal:
                    boundary.append(incoming)
                if id(unit.outlet) not in internal:
                    boundary.append(-outgoing)
                boundary.extend((duty, -rate))
            if not dynamic:
                continue
            for i in range(0, len(times) - 1, len(weights)):
                end = i + len(weights)
                delta = (inventory[end] - inventory[i]) / (
                    (times[end] - times[i]) * seconds
                )
                mean = fsum(w * f for w, f in zip(weights, flux[i + 1 : end + 1]))
                check(kind, f"{label} element ending {times[end]}", [mean, -delta])
    for (kind, component, t), terms in external.items():
        check(kind, f"external {component or kind} at {t}", terms)
    return dict(
        material_ok="material" not in failures,
        energy_ok="energy" not in failures,
        max_material_mol_s=maxima["material"],
        max_energy_w=maxima["energy"],
    ), list(failures.values())


def verify_dynamic(m, plan, dofs):
    checks, errors = model_checks(m)
    checks.update(dofs)
    if degrees_of_freedom(m) != 0:
        errors.append("Nonzero final degrees of freedom")
    for spec in plan["controllers"]:
        if spec.get("mv_bounds"):
            c = m.fs.component(spec["id"])
            for t, v in c.manipulated_var.items():
                if outside(v.value, pyo.value(c.mv_lb), pyo.value(c.mv_ub)):
                    checks["bounds_ok"] = False
                    errors.append(f"{v.name} outside controller bounds at {t}")
                    break
    balances, failures = conservation(m.fs, plan)
    checks.update(balances)
    return checks, errors + failures
