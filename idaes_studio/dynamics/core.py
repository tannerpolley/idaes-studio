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
"""IDAES transition, discretization and trajectory. Also embedded in exports."""

from math import isclose, isfinite
from time import monotonic

import pyomo.environ as pyo
from pyomo.environ import units as u
from pyomo.network import Arc, Port
from pyomo.dae import DerivativeVar
from pyomo.util.check_units import assert_units_consistent, check_units_equivalent
from pyomo.contrib.solver.common.results import SolutionStatus, TerminationCondition
import idaes.logger as idaeslog
from idaes.core.scaling import set_scaling_factor
from idaes.core.util.dyn_utils import (
    copy_values_at_time,
    find_comp_in_block_at_time,
    get_implicit_index_of_set,
)
from idaes.core.util.initialization import initialize_by_time_element
from idaes.core.util.model_statistics import degrees_of_freedom
from idaes.models.control.controller import (
    ControllerAntiwindupType,
    ControllerMVBoundType,
    ControllerType,
    PIDController,
)
from idaes.models.unit_models import Feed

from .verify import outside, residuals, verify_dynamic, supported_balance


def convert(q, target, units, key="value"):
    try:
        value = u.convert_value(
            q[key], from_units=units[q["units"]], to_units=u.get_units(target)
        )
    except Exception as exc:
        raise ValueError(
            f"Cannot convert {q['units']} for {target.name}: {exc}"
        ) from exc
    if not isfinite(value):
        raise ValueError(f"Nonfinite quantity for {target.name}")
    return value


def broadcast(fs, source, specs, units, expanded=False):
    """Map canonical VarData/ConstraintData indices, including enclosing blocks."""
    for spec in specs:
        src = source.find_component(spec["target"].removeprefix("fs."))
        if src is None or src.is_indexed():
            raise ValueError(f"Invalid steady specification {spec['target']}")
        timed = get_implicit_index_of_set(src, source.time) is not None
        if expanded and not timed:
            continue
        for t in fs.time if timed else [fs.time.first()]:
            obj = find_comp_in_block_at_time(fs, source, src, fs.time, t)

            def number(key):
                if spec.get("units") and spec[key] is not None:
                    return convert(spec, obj, units, key)
                return spec[key]

            if spec["op"] == "scale_spec":
                set_scaling_factor(obj, spec["factor"], overwrite=True)
            elif spec["op"] == "set_bounds":
                obj.setlb(number("lb"))
                obj.setub(number("ub"))
            else:
                if spec["op"] == "set_spec":
                    obj.set_value(number("value"))
                    if spec["fixed"]:
                        obj.fix()
                        continue
                obj.unfix()


def locate(fs, ref):
    """The variable of a target, by structure alone."""
    obj = fs.component(ref["unit"])
    for part in ref["variable"].split("."):
        if isinstance(obj, Port):
            obj = obj.vars.get(part)
        elif obj is not None and obj.ctype is pyo.Block and not obj.is_indexed():
            obj = obj.component(part)
        else:
            obj = None
        if obj is None:
            raise ValueError(f"Unknown dynamic target {ref}")
    if (
        obj.ctype is not pyo.Var
        or not obj.is_indexed()
        or next(obj.index_set().subsets()) is not fs.time
    ):
        raise ValueError(f"Expected a time-indexed Var at {ref}")
    component = ref.get("component")
    if obj.index_set().dimen != (2 if component else 1):
        raise ValueError(f"Missing or unexpected component for {ref}")
    if component:
        if (fs.time.first(), component) not in obj:
            raise ValueError(f"Invalid component for {ref}")
        obj = pyo.Reference(obj[:, component])
    return obj


def only_phase(unit, phase):
    """Whether a unit's control volume holds this phase and no other."""
    cv = None if unit is None else unit.component("control_volume")
    states = None if cv is None else cv.component("properties_out")
    return states is not None and all(
        list(state.phase_list) == [phase] for state in states.values()
    )


def missing_entries(fs, plan):
    """Entries of a plan that the structure of a flowsheet cannot satisfy."""
    refs = [c[k] for c in plan["controllers"] for k in ("cv", "mv")]
    found = []
    for ref in [*refs, *(e["target"] for e in plan["disturbances"])]:
        try:
            locate(fs, ref)
        except ValueError:
            component = f"[0,{ref['component']}]" if ref.get("component") else ""
            found.append(f"{ref['unit']}.{ref['variable']}{component}")
    for vessel in plan["holdups"]:
        if not only_phase(fs.component(vessel["unit"]), vessel["phase"]):
            found.append(f"{vessel['unit']} ({vessel['phase']} holdup)")
    return list(dict.fromkeys(found))


def resolve(fs, ref, writer):
    obj, unit = locate(fs, ref), fs.component(ref["unit"])
    if writer:
        port = unit.outlet if isinstance(unit, Feed) else unit.component("inlet")
        eligible = [unit.component("heat_duty")]
        if port is not None and not any(
            a.destination is port for a in fs.component_data_objects(Arc)
        ):
            eligible.extend(port.vars.values())
        if not any(
            v is not None and any(x is obj[fs.time.first()] for x in v.values())
            for v in eligible
        ):
            raise ValueError(f"Expected an independent inlet, feed or duty at {ref}")
    for t in fs.time:
        if t not in obj or obj[t].fixed != writer:
            raise ValueError(
                f"Expected {'fixed input' if writer else 'free CV'} at {ref}, time {t}"
            )
    return obj


def bind(fs, plan):
    writers = set()
    refs = []
    for c in plan["controllers"]:
        refs.extend([(c["cv"], False), (c["mv"], True)])
    refs.extend((e["target"], True) for e in plan["disturbances"])
    targets = []
    for ref, writer in refs:
        var = resolve(fs, ref, writer)
        if writer:
            for t in fs.time:
                if id(var[t]) in writers:
                    raise ValueError(f"Duplicate input or MV writer at {ref}")
                writers.add(id(var[t]))
        targets.append((ref, var))
    return targets


def geometry(fs, plan, units, initial):
    for vessel in plan["holdups"]:
        unit = fs.component(vessel["unit"])
        cv = unit.component("control_volume")
        phase = vessel["phase"]
        t0 = fs.time.first()
        required = (
            "volume",
            "material_holdup",
            "energy_holdup",
            "material_accumulation",
            "energy_accumulation",
        )
        if (
            not supported_balance(unit, t0)
            or not all(cv.component(k) is not None for k in required)
            or not only_phase(unit, phase)
        ):
            raise ValueError(
                f"Unsupported inventory or phase at {unit.name}, expected single-phase 0D balances"
            )
        volume = convert(vessel["volume"], cv.volume[t0], units)
        for t in fs.time:
            v = cv.volume[t]
            if (
                volume <= 0
                or outside(volume, v.lb, v.ub)
                or (v.fixed and v.value != volume)
            ):
                raise ValueError(f"Conflicting volume at {v.name}")
            v.fix(volume)
        if initial:
            state = cv.properties_out[t0]
            # Reject unsupported inventory bases before initializing the DAE.
            # A mass-based package needs an explicit molar mapping.
            u.convert(cv.energy_holdup[t0, phase], to_units=u.J)
            u.convert(cv.energy_accumulation[t0, phase], to_units=u.W)
            for j in state.component_list:
                u.convert(cv.material_holdup[t0, phase, j], to_units=u.mol)
                u.convert(cv.material_accumulation[t0, phase, j], to_units=u.mol / u.s)
                n = cv.material_holdup[t0, phase, j]
                n.set_value(
                    u.convert(
                        cv.volume[t0] * state.get_material_density_terms(phase, j),
                        to_units=u.get_units(n),
                    )
                )
                cv.material_accumulation[t0, phase, j].fix(0)
            energy = cv.energy_holdup[t0, phase]
            energy.set_value(
                u.convert(
                    cv.volume[t0] * state.get_energy_density_terms(phase),
                    to_units=u.get_units(energy),
                )
            )
            cv.energy_accumulation[t0, phase].fix(0)


def tune(fs, plan, units, targets, attach):
    t0 = fs.time.first()
    for i, spec in enumerate(plan["controllers"]):
        cv, mv = targets[2 * i][1], targets[2 * i + 1][1]
        bounds = spec.get("mv_bounds")
        name = spec["id"]
        if attach:
            if hasattr(fs, name):
                raise ValueError(f"Controller name {name} already in use")
            fs.add_component(
                name,
                PIDController(
                    process_var=cv,
                    manipulated_var=mv,
                    controller_type=ControllerType[spec["controller_type"]],
                    derivative_on_error=False,
                    calculate_initial_integral=True,
                    mv_bound_type=ControllerMVBoundType.SMOOTH_BOUND
                    if bounds
                    else ControllerMVBoundType.NONE,
                    antiwindup_type=ControllerAntiwindupType[spec["antiwindup"]],
                ),
            )
        c = fs.component(name)
        if bounds:
            lo, hi = (convert(bounds, mv[t0], units, k) for k in ("lower", "upper"))
            if not lo <= mv[t0].value <= hi or any(
                (v.lb is not None and lo < v.lb) or (v.ub is not None and hi > v.ub)
                for v in mv.values()
            ):
                raise ValueError(f"Incompatible MV bounds for {name}")
            c.mv_lb.set_value(lo)
            c.mv_ub.set_value(hi)
        for key in ("setpoint", "gain_p", "gain_i", "gain_d", "gain_b"):
            if spec.get(key):
                field = c.component(key)
                field.fix(convert(spec[key], field[t0], units))
        c.mv_ref.fix(mv[t0].value)
        for t in fs.time:
            if outside(mv[t0].value, mv[t].lb, mv[t].ub):
                raise ValueError(f"MV reference outside bounds at {mv[t].name}")
            if t != t0:
                mv[t].unfix()
        if spec["controller_type"] == "PID":
            c.negative_pv[t0].set_value(-cv[t0].value)
            c.derivative_term[t0].fix(0)


def discretize(m, grid):
    fs = m.fs
    derivatives = [
        d
        for d in m.component_objects(DerivativeVar)
        if d.get_continuousset_list() == [fs.time]
    ]
    assert_units_consistent(m)
    options = dict(grid)
    method = options.pop("method")
    pyo.TransformationFactory(method).apply_to(m, wrt=fs.time, **options)
    if (
        len(fs.time) != 1 + grid["nfe"] * grid.get("ncp", 1)
        or len(fs.time.get_finite_elements()) != grid["nfe"] + 1
    ):
        raise ValueError("Grid collapsed at Pyomo point precision")
    # Pyomo 6.11 forms derivative stencils with numeric time coordinates.
    # Restore the missing unit only on verified first-order time stencils.
    for d in derivatives:
        equations = d.parent_block().component(d.local_name + "_disc_eq")
        if equations is None or len(equations) * len(fs.time) != len(d) * (
            len(fs.time) - 1
        ):
            raise ValueError(f"Missing derivative equations for {d.name}")
        for idx, eq in equations.items():
            lhs, rhs = eq.expr.args
            if not eq.equality or lhs is not d[idx]:
                raise ValueError(f"Unrecognized derivative equation {eq.name}")
            if check_units_equivalent(lhs, rhs):
                continue
            if not check_units_equivalent(rhs, d.get_state_var()[idx]):
                raise ValueError(f"Unrecognized derivative RHS {eq.name}")
            corrected = rhs / fs.time_units
            if (
                not check_units_equivalent(lhs, corrected)
                or pyo.value(fs.time_units) != 1
            ):
                raise ValueError(f"Invalid derivative units at {eq.name}")
            eq.set_value(lhs == corrected)
    assert_units_consistent(m)


def profiles(fs, plan, units, targets):
    boundaries = fs.time.get_finite_elements()
    for i, event in enumerate(plan["disturbances"]):
        v = targets[2 * len(plan["controllers"]) + i][1]
        baseline = v[fs.time.first()].value
        delta = convert(event["change"], v[fs.time.first()], units)

        def boundary(t):
            nearest = min(boundaries, key=lambda x: abs(x - t))
            if abs(t - nearest) > 5e-7:
                raise ValueError(
                    f"Off-grid event at {t}, nearest usable time {nearest}"
                )
            return nearest

        start = boundary(event["start"])
        end = boundary(event["end"]) if event["type"] == "ramp" else None
        if start >= boundaries[-1] or (end is not None and end <= start):
            raise ValueError("Event collapses on transformed grid")
        for t in fs.time:
            fraction = (
                float(t > start)
                if end is None
                else min(1, max(0, (t - start) / (end - start)))
            )
            value = baseline + delta * fraction
            if outside(value, v[t].lb, v[t].ub):
                raise ValueError(f"Disturbance outside bounds at {v[t].name}")
            v[t].fix(value)


def prepare(m, steady, plan, specs, units):
    fs, source = m.fs, steady.fs
    t0 = fs.time.first()
    broadcast(fs, source, specs, units)
    copy_values_at_time(
        fs, source, t0, source.time.first(), copy_fixed=True, outlvl=idaeslog.ERROR
    )
    geometry(fs, plan, units, True)
    dofs = dict(steady_dof=degrees_of_freedom(steady), plant_dof=degrees_of_freedom(m))
    tune(fs, plan, units, bind(fs, plan), True)
    dofs["controller_dof"] = degrees_of_freedom(m)
    discretize(m, plan["discretization"])
    broadcast(fs, source, specs, units, True)
    geometry(fs, plan, units, False)
    targets = bind(fs, plan)
    tune(fs, plan, units, targets, False)
    for t in list(fs.time)[1:]:
        copy_values_at_time(fs, fs, t, t0, copy_fixed=False)
    profiles(fs, plan, units, targets)
    dofs["grid_dof"] = degrees_of_freedom(m)
    if dofs["grid_dof"]:
        raise ValueError(f"Nonzero grid degrees of freedom: {dofs}")
    return dofs, targets


def seed_values(fs, plan):
    result = []
    seen = set()
    for ref, var in bind(fs, plan):
        v = var[fs.time.first()]
        if id(v) not in seen:
            result.append(dict(target=ref, value=v.value, units=str(u.get_units(v))))
            seen.add(id(v))
    return result


def trace_sources(fs, plan, targets):
    """Keep lazy references so no future values enter an initialization prefix."""
    sources = []

    def label(ref):
        text = ref["variable"].replace(".", " ").replace("_", " ").capitalize()
        return f"{text} ({ref['component']})" if ref.get("component") else text

    def add(
        key,
        label,
        unit,
        kind,
        var,
        controller_id=None,
        setpoint=None,
        lower=None,
        upper=None,
    ):
        meta = dict(
            id=key,
            label=label,
            unit=unit,
            kind=kind,
            controller_id=controller_id,
            units=str(u.get_units(var[fs.time.first()])),
            setpoint=setpoint,
            lower=lower,
            upper=upper,
        )
        sources.append((meta, var))

    for i, spec in enumerate(plan["controllers"]):
        name = spec["id"]
        c = fs.component(name)
        for k, kind in enumerate(("cv", "mv")):
            ref, var = targets[2 * i + k]
            options = {}
            if kind == "cv":
                options["setpoint"] = c.setpoint[fs.time.first()].value
            elif spec.get("mv_bounds"):
                options.update(lower=pyo.value(c.mv_lb), upper=pyo.value(c.mv_ub))
            add(
                name + "." + kind,
                label(ref),
                ref["unit"],
                kind,
                var,
                name,
                **options,
            )
    for vessel in plan["holdups"]:
        name, phase = vessel["unit"], vessel["phase"]
        cv = fs.component(name).control_volume
        add(
            f"{name}.energy.{phase}",
            "Energy",
            name,
            "holdup",
            pyo.Reference(cv.energy_holdup[:, phase]),
        )
        for j in cv.properties_out[fs.time.first()].component_list:
            add(
                f"{name}.material.{phase}.{j}",
                str(j),
                name,
                "holdup",
                pyo.Reference(cv.material_holdup[:, phase, j]),
            )
    for i, event in enumerate(plan["disturbances"]):
        ref, var = targets[2 * len(plan["controllers"]) + i]
        add(f"input.{i}", label(ref), ref["unit"], "input", var)
    return sources


def reporting_resolution(var):
    units = u.get_units(var)
    for base, resolution in ((u.K, 0.001), (u.W, 0.1), (u.J, 0.01), (u.mol, 0.001)):
        if check_units_equivalent(units, base):
            return u.convert_value(resolution, from_units=base, to_units=units)
    return 0.001


def metrics(times, series, plan, sources):
    start = min((e["start"] for e in plan["disturbances"]), default=times[0])
    results = []
    ncp = plan["discretization"].get("ncp", 1)
    for trace, (_, var) in zip(series, sources):
        if trace["kind"] != "cv":
            continue
        deviations = [
            (i, v - trace["setpoint"])
            for i, v in enumerate(trace["values"])
            if times[i] >= start - 5e-7
        ]
        peak = max(abs(d) for _, d in deviations)
        last = max(
            (i for i, d in deviations if abs(d) > 0.02 * peak),
            default=deviations[0][0] - 1,
        )
        settling = None
        if peak < 0.5 * reporting_resolution(var[times[0]]):
            settling = 0.0
        elif last + 1 + ncp < len(times):
            settling = max(0, times[last + 1] - start)
        results.append(
            dict(
                controller_id=trace["controller_id"],
                peak_deviation=peak,
                overshoot=max(0, max(d for _, d in deviations)),
                settling_time=settling,
            )
        )
    return results


def check_initial(fs, source):
    for v in source.component_data_objects(pyo.Var):
        if get_implicit_index_of_set(v, source.time) is not None:
            new = find_comp_in_block_at_time(fs, source, v, fs.time, fs.time.first())
            if not isclose(new.value, v.value, rel_tol=1e-7, abs_tol=1e-8):
                raise ValueError(
                    f"Initial state mismatch at {new.name}: {new.value} vs {v.value}"
                )


def simulate(m, steady, plan, prepared, solver, progress, deadline):
    dofs, targets = prepared
    fs = m.fs
    sources = trace_sources(fs, plan, targets)
    times = list(fs.time)
    ncp = plan["discretization"].get("ncp", 1)
    result = dict(time=[], series=[], metrics=[], checks=None)

    def collect(count):
        prefix = times[:count]
        series = [
            dict(meta, values=[pyo.value(v[t]) for t in prefix]) for meta, v in sources
        ]
        result.update(time=prefix, series=series)

    class ReportingSolver:
        count = 0
        next_update = 0

        def solve(self, model, **kwargs):
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError("Dynamic job deadline exceeded")
            solved = solver.solve(
                model,
                **kwargs,
                time_limit=remaining,
                writer_config={"linear_presolve": False},
                solver_options={"tol": 1e-9, "constr_viol_tol": 1e-8},
                load_solutions=False,
                raise_exception_on_nonoptimal_result=False,
            )
            if solved.solution_status != SolutionStatus.optimal:
                if solved.solution_status != SolutionStatus.noSolution:
                    solved.solution_loader.load_vars()
                _, raw, relative, worst = residuals(model)
                reason = f"{solved.termination_condition} at solve {self.count}, {worst}, raw {raw}, relative {relative}"
                timeout = (
                    solved.termination_condition == TerminationCondition.maxTimeLimit
                )
                error = TimeoutError(reason) if timeout else ValueError(reason)
                if model is fs:
                    start = 1 + (self.count - 1) * ncp
                    nodes = times[start : start + ncp] if self.count else times[:1]
                    values = {
                        v.name: v.value
                        for v in fs.component_data_objects(pyo.Var)
                        if get_implicit_index_of_set(v, fs.time) in nodes
                        and v.value is not None
                        and isfinite(v.value)
                    }
                    error.iterate_details = dict(
                        failed_iterate=dict(
                            element=self.count, time=nodes, values=values
                        )
                    )
                raise error
            solved.solution_loader.load_solution()
            if model is fs:
                if self.count == 0:
                    check_initial(fs, steady.fs)
                self.count += 1
                if monotonic() >= self.next_update:
                    collect(1 + (self.count - 1) * ncp)
                    progress("initialize", result)
                    self.next_update = monotonic() + 0.15
            return solved

    reporting = ReportingSolver()
    progress("initialize", result)
    try:
        initialize_by_time_element(
            fs, fs.time, solver=reporting, fix_diff_only=False, outlvl=idaeslog.ERROR
        )
    finally:
        if reporting.count:
            collect(1 + (reporting.count - 1) * ncp)
            progress("initialize", result)
    progress("solve", result)
    try:
        reporting.solve(m)
    finally:
        collect(len(times))
        progress("solve", result)
    progress("verify", result)
    check_initial(fs, steady.fs)
    result["checks"], errors = verify_dynamic(m, plan, dofs)
    result["metrics"] = metrics(times, result["series"], plan, sources)
    progress("verify", result)
    if errors:
        raise ValueError(", ".join(errors))
    return result
