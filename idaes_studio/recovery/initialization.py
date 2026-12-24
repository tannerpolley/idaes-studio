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
"""Sequential tear propagation and per-unit initialization with fallbacks."""

from contextlib import contextmanager

import networkx as nx
from idaes import logger as idaeslog
from idaes.core import StateBlockData
from idaes.core.initialization import BlockTriangularizationInitializer
from idaes.core.initialization.initializer_base import StoreState
from idaes.core.util.model_serializer import from_json, to_json
from idaes.models.properties.modular_properties.base.utility import (
    estimate_Tbub,
    estimate_Tdew,
    identify_VL_component_list,
)
from idaes.models.unit_models.feed import FeedData
from pyomo.common.collections import ComponentMap, ComponentSet
from pyomo.core.expr.numeric_expr import ExternalFunctionExpression
from pyomo.core.expr.visitor import identify_components, identify_variables
from pyomo.environ import Block, Constraint, Var, value
from pyomo.network import Arc, SequentialDecomposition

from idaes_studio.adapters.conserved import restore_specs, run_initializer
from idaes_studio.adapters.pipeline import _component, _units

from .contracts import TearSummary, UnitInitResult


@contextmanager
def _preserve_specs(block):
    # Legacy routines and network propagation can exit with inputs fixed.
    state = to_json(block, wts=StoreState, return_dict=True)
    try:
        yield
    except BaseException:
        from_json(block, sd=state, wts=StoreState)
        raise
    restore_specs(block, state)


def _reset_invalid_start(unit):
    changed = False
    # Some property expressions (e.g. fractional powers above the critical
    # temperature) cannot even be evaluated at a corner start. Reuse the
    # model's own constant defaults for free guesses before the legacy retry.
    for c in unit.component_data_objects(Constraint, active=True):
        if any(v.value is None for v in identify_variables(c.body)):
            continue
        x = value(c.body, exception=False)
        if x is None or isinstance(x, complex):
            for v in unit.component_data_objects(Var, active=True):
                rule = getattr(v.parent_component(), "_rule_init", None)
                if not v.fixed and rule is not None and rule.constant():
                    default = value(rule(v.parent_block(), v.index()), exception=False)
                    if default is not None and v.value != default:
                        v.set_value(default)
                        changed = True
            break
    return changed


def _unit(unit, rt):
    uid = unit.name.removeprefix("fs.")
    rt.stage(f"recovery:unit_initialize:{uid}")
    errors = []
    for method, initialize in (
        (
            "default_initializer",
            lambda: run_initializer(unit.default_initializer(), unit),
        ),
        ("legacy_initialize", lambda: unit.initialize(outlvl=idaeslog.WARNING)),
        (
            "block_triangularization",
            lambda: BlockTriangularizationInitializer().initialize(unit),
        ),
    ):
        try:
            with _preserve_specs(unit):
                reset = method == "legacy_initialize" and _reset_invalid_start(unit)
                initialize()
        except Exception as exc:
            errors.append(f"{method}: {type(exc).__name__}: {exc}")
            rt.check_cancelled()
        else:
            if reset:
                return UnitInitResult(
                    unit_id=uid,
                    method="domain_reset_initialize",
                    status="ok",
                    message="Reset invalid starting values to model defaults before initialization.",
                )
            return UnitInitResult(unit_id=uid, method=method, status="ok")
    return UnitInitResult(
        unit_id=uid, method="none", status="failed", message="; ".join(errors)
    )


def _guesses(seq, graph, arc):
    port = arc.destination
    unit = port.parent_block()
    sources = nx.bfs_tree(graph, unit, reverse=True)
    feed = next(
        (
            u.outlet
            for u in sources
            if isinstance(u, FeedData)
            and u.config.property_package
            is getattr(getattr(unit, "config", None), "property_package", None)
            and u.outlet.vars.keys() == port.vars.keys()
        ),
        None,
    )
    guesses = {}
    source = "current"
    for name, member in port.vars.items():
        for k, var in member.items():
            if value(var, exception=False) is not None:
                continue
            guess = (
                value(feed.vars[name][k], exception=False)
                if feed is not None and k in feed.vars[name]
                else None
            )
            if guess is None:
                source = "default"
                rule = getattr(var.parent_component(), "_rule_init", None)
                if rule is not None and rule.constant():
                    guess = value(
                        rule(var.parent_block(), var.index()), exception=False
                    )
                if guess is None:
                    guess = 1
                if var.lb is not None:
                    guess = max(guess, var.lb)
                if var.ub is not None:
                    guess = min(guess, var.ub)
            elif source != "default":
                source = "feed"
            if member.is_indexed():
                guesses.setdefault(name, {})[k] = guess
            else:
                guesses[name] = guess
    if guesses:
        seq.set_guesses_for(port, guesses)
    return source


class _Sequence(SequentialDecomposition):
    """Pyomo returns histories from the tear solvers but discards them in run."""

    def solve_tear_direct(self, **kwargs):
        self.histories.append(super().solve_tear_direct(**kwargs))

    def solve_tear_wegstein(self, **kwargs):
        self.histories.append(super().solve_tear_wegstein(**kwargs))


def _seed_acyclic(graph, failed, original):
    """Recover usable state guesses after a failed pass at a domain corner."""
    for unit in failed:
        feeds = [
            b
            for upstream in nx.bfs_tree(graph, unit, reverse=True)
            for b in upstream.component_data_objects(Block)
            if isinstance(b, StateBlockData)
            and b.component("flow_mol") is not None
            and b.flow_mol.is_variable_type()
            and b.flow_mol.fixed
            and b.flow_mol.value is not None
        ]
        if not feeds:
            continue
        seeded = False
        for b in unit.component_data_objects(Block):
            if not isinstance(b, StateBlockData) or b in feeds:
                continue
            # An inlet with a matching property package supplies consistent
            # secondary quantities as well as flow, composition and temperature.
            source = max(
                (s for s in feeds if s.params is b.params),
                key=lambda s: s.flow_mol.value,
                default=None,
            )
            if source is None:
                continue
            for v in b.component_data_objects(Var):
                src = source.find_component(v.local_name)
                if (
                    not v.fixed
                    and src is not None
                    and src.is_variable_type()
                    and src.value is not None
                    and src.value in v.domain
                ):
                    v.set_value(src.value, skip_validation=True)
                    seeded = True
        for v in unit.component_data_objects(Var):
            if (
                not v.fixed
                and not isinstance(v.parent_block(), StateBlockData)
                and v in original
            ):
                v.set_value(original[v], skip_validation=True)
        if seeded:
            yield UnitInitResult(
                unit_id=unit.name.removeprefix("fs."),
                method="feed_seeded",
                status="ok",
                message="Applied starting values from a matching feed after initialization failed.",
            )


def _linked_inlet(unit, rt):
    """Propagate an inlet linked by explicit equalities across a package boundary."""
    port = getattr(unit, "inlet", None)
    cv = getattr(unit, "control_volume", None)
    if port is None or port.sources() or cv is None or not hasattr(cv, "properties_in"):
        return None
    inlet = ComponentSet(port.iter_vars())
    links = ComponentMap()
    for c in unit.parent_block().component_data_objects(
        Constraint, active=True, descend_into=False
    ):
        if c.equality:
            for a, b in (c.expr.args, reversed(c.expr.args)):
                if a in inlet and not a.fixed and value(b, exception=False) is not None:
                    links[a] = b
    if not links or any(not v.fixed and v not in links for v in inlet):
        return None
    with _preserve_specs(unit):
        for v, expr in links.items():
            v.fix(value(expr))
        cv.estimate_outlet_state(always_estimate=True)
        for b in (*cv.properties_in.values(), *cv.properties_out.values()):
            if (
                b.component("temperature_bubble") is not None
                and b.component("temperature_dew") is not None
                and getattr(b.params.config, "phase_equilibrium_state", None)
            ):
                if b.component("flow_mol_comp") is not None:
                    for j in b.component_list:
                        if not b.mole_frac_comp[j].fixed:
                            b.mole_frac_comp[j].set_value(
                                value(b.flow_mol_comp[j] / b.flow_mol)
                            )
                # A full state initializer deactivates lifted property definitions
                # during its bubble/dew solve, leaving those variables free.
                for pair, method in b.params.config.phase_equilibrium_state.items():
                    liquid, _, raoult, henry, _, _ = identify_VL_component_list(b, pair)
                    if raoult:
                        args = (b, b.temperature.get_units(), raoult, henry, liquid)
                        b.temperature_bubble[pair].set_value(estimate_Tbub(*args))
                        b.temperature_dew[pair].set_value(estimate_Tdew(*args))
                    method.calculate_teq(b, pair)
                b.params.config.state_definition.state_initialization(b)
            # Lifted property expressions must track their defining right sides
            # at the new state, particularly logarithm and denominator arguments.
            for c in b.component_data_objects(Constraint, active=True):
                if not c.equality:
                    continue
                lhs, rhs = c.expr.args
                if not getattr(lhs, "is_variable_type", lambda: False)() or lhs.fixed:
                    continue
                if (
                    next(identify_components(rhs, {ExternalFunctionExpression}), None)
                    is None
                ):
                    continue
                x = value(rhs, exception=False)
                if x is not None and x in lhs.domain:
                    lhs.set_value(x)
        result = _unit(unit, rt)
        result.method = "transfer_propagated"
        result.message = "Applied the transfer equations to the inlet. " + (
            "Unit initialization succeeded."
            if result.status == "ok"
            else "Unit initialization failed."
        )
        return result


def tear_warm_start(m, rt, plan, results):
    seq = _Sequence(
        tear_method=plan.tear_method,
        iterLim=plan.tear_iter_lim,
        tol=plan.tear_tol,
        select_tear_method="heuristic",
    )
    seq.histories = []
    graph = seq.create_graph(m)
    tears = seq.tear_set_arcs(graph, method="heuristic")
    seq.set_tear_set(tears)
    order = seq.calculation_order(graph)
    sources = [_guesses(seq, graph, arc) for arc in tears]
    summary = TearSummary(
        tear_arcs=[a.name for a in tears],
        order=[[u.name.removeprefix("fs.") for u in level] for level in order],
        method=plan.tear_method,
        converged=False,
        guess_source=next(
            (s for s in ("default", "feed", "current") if s in sources), None
        ),
    )

    failed = set()
    original = (
        ComponentMap(
            (v, v.value)
            for v in m.component_data_objects(Var)
            if not v.fixed and v.value is not None
        )
        if not tears
        else {}
    )

    def callback(unit):
        if "unit_initialize" in plan.stages:
            result = _unit(unit, rt)
            results.append(result)
            if result.status == "failed":
                failed.add(unit)
            else:
                failed.discard(unit)

    with _preserve_specs(m):
        seq.run(m, callback)
    if failed and not tears:
        results.extend(_seed_acyclic(graph, failed, original))
    # Network propagation sees only arcs. Explicit transfer equations can
    # join two otherwise disconnected parts of the graph.
    if "unit_initialize" in plan.stages:
        for unit in graph:
            if graph.in_degree(unit):
                continue
            try:
                result = _linked_inlet(unit, rt)
            except Exception as exc:
                rt.check_cancelled()
                result = UnitInitResult(
                    unit_id=unit.name.removeprefix("fs."),
                    method="none",
                    status="failed",
                    message=str(exc),
                )
            if result is not None:
                results.append(result)
    histories = [h for h in seq.histories if h]
    if histories:
        summary.iterations = sum(len(h) - 1 for h in histories)
        summary.final_error = max(float(abs(h[-1]).max()) for h in histories)
    summary.converged = not tears or (
        summary.final_error is not None and summary.final_error < plan.tear_tol
    )
    return summary


def initialize_units(m, rt, plan, hooks=None):
    results = []
    with rt.legacy_ipopt():
        hook = getattr(hooks, "custom_init", None)
        if (
            plan.use_hooks
            and hook
            and not plan.units
            and "unit_initialize" in plan.stages
        ):
            try:
                with _preserve_specs(m):
                    hook(m)
            except Exception as exc:
                results.append(
                    UnitInitResult(
                        unit_id="", method="hook", status="failed", message=str(exc)
                    )
                )
                rt.check_cancelled()
            else:
                return None, [UnitInitResult(unit_id="", method="hook", status="ok")]
        has_arcs = next(m.component_data_objects(Arc), None) is not None
        if "tear_warm_start" in plan.stages and has_arcs and not plan.units:
            return tear_warm_start(m, rt, plan, results), results
        if "unit_initialize" in plan.stages:
            units = (
                [_component(m, name) for name in plan.units]
                if plan.units
                else _units(m)
            )
            if has_arcs:
                seq = SequentialDecomposition(select_tear_method="heuristic")
                order = seq.calculation_order(seq.create_graph(m))
                rank = {u: i for i, level in enumerate(order) for u in level}
                units.sort(key=lambda u: rank.get(u, len(order)))
            for unit in units:
                results.append(_unit(unit, rt))
    return None, results
