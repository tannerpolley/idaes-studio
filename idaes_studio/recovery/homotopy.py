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
"""Select fixed specifications and follow feasible anchors to the target."""

import time
from itertools import islice

import networkx as nx
from idaes.core.solvers.homotopy import homotopy
from idaes.core.util.exceptions import ConfigurationError
from idaes.models.unit_models.separator import SeparatorData
from pyomo.environ import TerminationCondition, Var
from pyomo.network import SequentialDecomposition

from idaes_studio.adapters.pipeline import _component
from idaes_studio.kernel.checkpoint import (
    apply_partial_warm_start,
    restore_checkpoint,
    variables_in,
)

from .contracts import HomotopyTelemetry, HomotopyVar
from .initialization import initialize_units
from .solve import solve_stage
from .verify import verify


def _spec(v, anchor, target):
    return HomotopyVar(
        name=v.name,
        anchor=anchor,
        target=target,
        units=str(v.get_units()) if v.get_units() is not None else None,
    )


def user_specs(m, spec):
    variables = [_component(m, name) for name in spec.variables]
    anchors = spec.anchors if spec.anchors is not None else [v.value for v in variables]
    if not variables or not all(v.fixed for v in variables):
        raise ValueError("Continuation requires fixed specification variables.")
    result = []
    for v, a, t in zip(variables, anchors, spec.targets, strict=True):
        if (v.lb is not None and min(a, t) < v.lb) or (
            v.ub is not None and max(a, t) > v.ub
        ):
            raise ValueError("A continuation specification is outside its bounds.")
        result.append(_spec(v, a, t))
    return result


def anchor_candidates(m, rt, user=()):
    if user:
        yield "user", user, None
    fixed = [v for v in m.component_data_objects(Var, active=True) if v.fixed]
    for meta in rt.store.list():
        if (
            meta.struct_hash == rt.metadata["struct_hash"]
            and (meta.solve_summary or {}).get("status") == "converged"
        ):
            _, state = rt.store._read(meta.name)
            old = variables_in(state)
            specs = [
                _spec(v, old[v.name]["value"], v.value)
                for v in fixed
                if old.get(v.name, {}).get("value") not in (None, v.value)
            ]
            if specs:
                yield "last_converged_snapshot", specs, state
            break

    graph = SequentialDecomposition().create_graph(m)
    splits = []
    for unit, dest, edge in graph.edges(data=True):
        if isinstance(unit, SeparatorData) and nx.has_path(graph, dest, unit):
            outlet = edge["arc"].source.local_name
            for idx, v in getattr(unit, "split_fraction", {}).items():
                if (
                    v.fixed
                    and idx[1] == outlet
                    and v.value > 0.1
                    and (v.lb is None or v.lb <= 0.1)
                ):
                    splits.append(_spec(v, 0.1, v.value))
    if splits:
        yield "recycle_split", splits, None
    extents = [
        _spec(v, 0.1 * v.value, v.value)
        for v in fixed
        if v.parent_component().local_name in ("conversion", "rate_reaction_extent")
        and v.value
    ]
    if extents:
        yield "reaction_extent", extents, None


def _continue(m, rt, variables, targets):
    rt.check_cancelled()
    settings = dict(
        max_solver_iterations=100,
        max_solver_time=min(120, rt.deadline - time.monotonic()),
        step_init=0.1,
        step_cut=0.5,
        iter_target=4,
        step_accel=0.5,
        max_step=1,
        min_step=1e-3,
        max_eval=60,
    )
    with rt.legacy_ipopt():
        try:
            return homotopy(m, variables, targets, **settings)
        except ConfigurationError as exc:
            # Some IDAES versions enforce a 0.01 floor before the first solver call.
            if "Invalid value for min_step" not in str(exc):
                raise
            settings["min_step"] = 0.01
            return homotopy(m, variables, targets, **settings)


def continue_solution(m, rt, plan, hooks, start, user, settings, stage):
    info = stage.homotopy = HomotopyTelemetry()
    warm = plan.model_copy(update={"stages": ["tear_warm_start", "unit_initialize"]})
    # Materialize before any specification changes can affect the next candidate.
    candidates = list(islice(anchor_candidates(m, rt, user), 2))
    checked = None
    for source, specs, state in candidates:
        restore_checkpoint(m, start)
        rt.check_cancelled()
        info.candidates_tried.append(source)
        info.anchor_source, info.variables = source, specs
        info.anchor_converged = False
        info.progress = 0
        variables = [_component(m, spec.name) for spec in specs]
        if state:
            apply_partial_warm_start(m, state)
        for v, spec in zip(variables, specs):
            v.fix(spec.anchor)
        if source in ("recycle_split", "reaction_extent"):
            initialize_units(m, rt, warm, hooks)
        for attempt in range(2):
            if attempt:
                initialize_units(m, rt, warm, hooks)
            status = rt.primary(
                m,
                options=settings["options"],
                require_duals=settings["require_duals"],
                load_failed_iterate=True,
            )
            info.termination = rt.termination
            if status in ("cancelled", "timeout"):
                return status, None
            if status == "converged":
                info.anchor_converged = True
                break
        if not info.anchor_converged:
            continue
        condition, progress, steps = _continue(
            m, rt, variables, [s.target for s in specs]
        )
        info.progress = progress
        info.steps += steps
        info.termination = rt.termination = condition.name
        if condition == TerminationCondition.optimal and progress == 1:
            stage.solve, change = solve_stage(m, rt, **settings, polish_only=True)
            status = stage.solve.status
            if status in ("cancelled", "timeout"):
                return status, None
            checked = verify(
                m,
                plan.tol,
                solve=stage.solve,
                change=change,
                restoration_failed=status != "converged",
            )
            if checked.passed:
                return "converged", checked
    return "failed", checked
