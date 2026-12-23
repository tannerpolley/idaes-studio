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
"""Staged initialization, scaling, continuation and epsilon-constraint studies."""

from pyomo.contrib.pynumero.asl import AmplInterface
from pyomo.environ import (
    Block,
    Constraint,
    Objective,
    TerminationCondition,
    Var,
    units as pyo_units,
    value,
)
from pyomo.network import Arc, SequentialDecomposition

from idaes.core import UnitModelBlockData
from idaes.core.initialization import BlockTriangularizationInitializer
from idaes.core.scaling import AutoScaler, CustomScalerBase
from idaes.core.solvers.homotopy import homotopy as continue_solution
from idaes.core.util.model_statistics import degrees_of_freedom
from idaes_studio.contracts.kernel_msgs import ErrorDetail
from idaes_studio.contracts.mcp_io import ParetoPoint
from idaes_studio.kernel.checkpoint import (
    apply_partial_warm_start,
    capture_checkpoint,
    restore_checkpoint,
)
from idaes_studio.workspace.schema import is_acyclic


def _component(m, target):
    if not isinstance(target, str):
        return target
    component = m.find_component(target)
    if component is None and hasattr(m, "fs"):
        component = m.fs.find_component(target.removeprefix("fs."))
    if component is None:
        raise ValueError(f"Unknown component {target}")
    return component


def _units(m):
    return [
        b
        for b in m.component_data_objects(Block, active=True)
        if isinstance(b, UnitModelBlockData)
    ]


def _connected_units(m):
    """Return the units on an acyclic network, or nothing if it needs another order."""
    edges = []
    for arc in m.component_data_objects(Arc):
        units = [port.parent_block() for port in arc.ports]
        if not arc.directed or any(
            not isinstance(unit, UnitModelBlockData) or _top_unit(unit) is not unit
            for unit in units
        ):
            return []
        edges.append([unit.name for unit in units])
    return {name for edge in edges for name in edge} if is_acyclic(edges) else []


def _top_unit(block):
    top = block
    while (block := block.parent_block()) is not None:
        if isinstance(block, UnitModelBlockData):
            top = block
    return top


def initialize_flowsheet(m, strategy="auto", targets=None, options=None, *, hooks=None):
    """Initialize selected blocks or the flowsheet, returning the strategies used."""
    options = options or {}
    hook = getattr(hooks, "custom_init", None)
    isolated = []
    if strategy == "auto":
        strategy = "hook" if hook else "unit_default"
        # Downstream units need the upstream state as their starting point.
        if not hook and not targets and (connected := _connected_units(m)):
            strategy = "sequential"
            isolated = [u for u in _units(m) if _top_unit(u).name not in connected]
    if strategy == "hook":
        if hook is None:
            raise ValueError("hooks.custom_init is required")
        hook(m, **options)
        return ["hook"]
    blocks = [_component(m, t) for t in targets or []]
    if strategy in ("block_triangular", "block_triangularization"):
        for block in blocks or [m]:
            BlockTriangularizationInitializer(**options).initialize(block)
        return ["block_triangular"]
    if strategy not in ("default", "unit_default", "legacy", "sequential"):
        raise ValueError(f"Unknown initialization strategy {strategy}")

    def initialize(unit):
        initializer = getattr(unit, "default_initializer", None)
        if initializer is not None and strategy != "legacy":
            try:
                initializer(**options).initialize(unit)
                return
            except NotImplementedError:
                if not hasattr(unit, "initialize"):
                    raise
        unit.initialize(**options)

    if strategy == "sequential":
        decomposition = SequentialDecomposition()
        decomposition.options.tear_method = "Wegstein"
        decomposition.options.select_tear_method = "heuristic"
        free = [v for v in m.component_data_objects(Var) if not v.fixed]
        try:
            decomposition.run(
                m,
                lambda unit: initialize(unit) if not blocks or unit in blocks else None,
            )
        except Exception:
            # Pyomo leaves the inlets it passed values to fixed after a failure.
            for v in free:
                v.unfix()
            raise
        for unit in isolated:
            initialize(unit)
    else:
        for unit in blocks or _units(m):
            initialize(unit)
    return [strategy]


def _scale(m, hooks, runtime):
    runtime.stage("scaling")
    hook = getattr(hooks, "custom_scaling", None)
    if hook:
        hook(m)
    for unit in _units(m):
        scaler = getattr(unit, "default_scaler", None)
        if isinstance(scaler, type) and issubclass(scaler, CustomScalerBase):
            try:
                scaler().scale_model(unit)
            except (TypeError, KeyError, AttributeError):
                # Upstream IDAES generic property scalers can raise TypeError when
                # vapor-only components have phase_equilibrium_form=None.
                runtime.stage(f"skip_scaler_{unit.local_name}")
    auto = AutoScaler(overwrite=False)
    auto.scale_variables_by_magnitude(m)
    # AutoScaler indexes a full Jacobian by position in its equality-only
    # list. An earlier inequality silently assigns the wrong row norm.
    constraints = list(m.component_data_objects(Constraint, active=True))
    if any(not c.equality for c in constraints):
        runtime.stage("skip_jacobian_inequalities")
    elif (
        constraints
        and AmplInterface.available()
        and all(v.value is not None for v in m.component_data_objects(Var, active=True))
    ):
        auto.scale_constraints_by_jacobian_norm(m)


def _precheck(m, mode):
    dof = degrees_of_freedom(m)
    if dof < 0 or (mode == "simulate" and dof):
        raise ValueError(f"Model has {dof} degrees of freedom in {mode} mode")
    objectives = list(m.component_data_objects(Objective, active=True))
    if len(objectives) > 1 or (mode == "optimize" and not objectives):
        raise ValueError("Optimization requires exactly one active objective")
    if (
        not objectives
        and next(m.component_data_objects(Constraint, active=True), None) is None
    ):
        raise ValueError("No active constraints or objective")
    for v in m.component_data_objects(Var, active=True):
        if v.fixed and v.value is None:
            raise ValueError(f"Fixed variable {v.name} has no value")


def run_solve_pipeline(
    m,
    runtime,
    *,
    mode="simulate",
    pipeline="auto",
    options=None,
    hooks=None,
    initialize=None,
    warm_start=None,
    homotopy=None,
    sweep=None,
    require_duals=False,
    **job,
):
    """Run one job. Homotopy variables start fixed at their known feasible values.

    homotopy={"variables": ["fs.feed"], "targets": [2.0], "step_init": 0.2}
    first tries the target directly, then continues from the original point.
    """

    mode = mode or "simulate"
    options = dict(options or {})
    recovery = options.pop("studio_recovery", None)
    if pipeline == "guided":
        from idaes_studio.recovery.contracts import RecoveryPlan
        from idaes_studio.recovery.ladder import run_guided

        plan = RecoveryPlan.model_validate(recovery or {})
        return runtime.solve(
            m,
            operation=lambda rt: run_guided(
                m, rt, plan=plan, options=options, hooks=hooks, mode=mode,
                require_duals=require_duals or mode == "optimize",
            ),
            mode=mode,
            **job,
        )

    def operation(rt):
        if pipeline not in ("auto", "direct", "homotopy"):
            raise ValueError(f"Unknown pipeline {pipeline}")
        rt.stage("precheck")
        _precheck(m, mode)
        if warm_start is not None:
            rt.stage("warm_start")
            apply_partial_warm_start(m, warm_start)
        if initialize or (
            pipeline == "auto"
            and initialize is not False
            and any(v.value is None for v in m.component_data_objects(Var, active=True))
        ):
            rt.stage("initialize")
            with rt.legacy_ipopt():
                initialize_flowsheet(
                    m,
                    hooks=hooks,
                    **(initialize if isinstance(initialize, dict) else {}),
                )
        if pipeline == "auto":
            _scale(m, hooks, rt)
        if sweep is not None:
            return _sweep(m, rt, options=options, **sweep)
        if homotopy is not None:
            settings = dict(homotopy)
            variables = [_component(m, name) for name in settings.pop("variables")]
            targets = settings.pop("targets")
            if len(variables) != len(targets) or not all(v.fixed for v in variables):
                raise ValueError("Provide one target per fixed homotopy variable")
            start = capture_checkpoint(m)
            for var, target in zip(variables, targets):
                var.fix(target)
        if pipeline != "homotopy":
            status = rt.primary(
                m, options=options, require_duals=mode == "optimize" or require_duals
            )
            if status not in ("failed", "infeasible") or homotopy is None:
                return status
            rt.stage(f"primary_{status}_{rt.termination}")
        elif homotopy is None:
            raise ValueError("Missing homotopy settings")
        rt.stage("homotopy")
        restore_checkpoint(m, start)
        with rt.legacy_ipopt():
            condition, progress, steps = continue_solution(
                m, variables, targets, **settings
            )
        rt.termination = condition.name
        rt.stage(f"homotopy_{steps}_steps_{progress:g}")
        if condition == TerminationCondition.optimal:
            return "converged"
        return (
            "infeasible" if condition == TerminationCondition.infeasible else "failed"
        )

    return runtime.solve(m, operation=operation, mode=mode, **job)


def _sweep(
    m,
    rt,
    *,
    parameter=None,
    constraint=None,
    epsilons=None,
    values=(),
    outputs=(),
    warm_start=True,
    options=None,
    specs=None,
    **_unused,
):
    """A mutable parameter, fixed variable, or inequality constraint sets epsilon."""
    if epsilons is None:
        if values and all(isinstance(v, (int, float)) for v in values):
            epsilons = list(values)
            output_names = list(outputs)
        else:
            epsilons = []
            output_names = list(outputs) or list(values)
    else:
        output_names = list(outputs) or [v for v in values if isinstance(v, str)]
    if not epsilons:
        raise ValueError("Provide at least one epsilon")

    target_name = parameter if parameter is not None else constraint
    if target_name is None:
        raise ValueError("Provide a sweep parameter or constraint")
    rhs = _component(m, target_name)
    is_constraint = isinstance(rhs, Constraint) or getattr(rhs, "ctype", None) is Constraint
    if is_constraint:
        body_units = pyo_units.get_units(rhs.body)
        if rhs.upper is not None and rhs.lower is None:
            def set_epsilon(eps):
                bound = eps * body_units if body_units is not None else eps
                rhs.set_value((None, rhs.body, bound))
        elif rhs.lower is not None and rhs.upper is None:
            def set_epsilon(eps):
                bound = eps * body_units if body_units is not None else eps
                rhs.set_value((bound, rhs.body, None))
        else:
            raise ValueError(
                "Sweep constraint must be a one-sided inequality (<= or >=)"
            )
    elif (
        rhs.is_variable_type()
        and rhs.fixed
        or rhs.is_parameter_type()
        and rhs.parent_component().mutable
    ):
        set_epsilon = rhs.set_value
    else:
        raise ValueError(
            "Sweep target must be a fixed variable, mutable parameter, or inequality constraint"
        )
    objective = next(m.component_data_objects(Objective, active=True))
    recorded_outputs = [_component(m, v) for v in output_names]
    initial_state = capture_checkpoint(m) if not warm_start else None
    status = "converged"
    failure = None
    for i, epsilon in enumerate(epsilons):
        rt.stage(f"pareto_{i}")
        before = capture_checkpoint(m)
        if not warm_start and initial_state is not None:
            restore_checkpoint(m, initial_state)
        set_epsilon(epsilon)
        try:
            result = rt.primary(m, options=options, require_duals=True)
            error = None
        except Exception as exc:
            result = "failed"
            error = ErrorDetail(code="SOLVE_FAILED", message=str(exc))
        point = ParetoPoint(epsilon=epsilon, status=result, error=error)
        if result == "converged":
            point.objective = value(objective)
            point.values = {v.name: value(v) for v in recorded_outputs}
            point.snapshot = f"pareto-{rt.job_id}-{i}"
            rt.store.save(
                m,
                point.snapshot,
                **rt.metadata,
                specs=specs,
                solve_summary=point.model_dump(mode="json"),
            )
        else:
            if error is None:
                point.error = ErrorDetail(
                    code="CANCELLED" if result == "cancelled" else "SOLVE_FAILED",
                    message=rt.termination or result,
                    details=rt.last_row.model_dump() if rt.last_row else {},
                )
            restore_checkpoint(m, before)
            status = result
            failure = (rt.termination or result, rt.last_row, rt.iterations)
        rt.pareto.append(point)
        if result in ("cancelled", "timeout"):
            break
    if failure:
        # Keep the run summary consistent with its failed point even when
        # later epsilons converge from the last feasible warm start.
        rt.termination, rt.last_row, rt.iterations = failure
    return status


def run_pareto_sweep(
    m, runtime, *, parameter, epsilons, values=(), options=None, specs=None, **job
):
    """Optimize successive epsilon bounds from the last converged primal values."""
    return run_solve_pipeline(
        m,
        runtime,
        mode="optimize",
        options=options,
        sweep=dict(parameter=parameter, epsilons=epsilons, values=values, specs=specs),
        **job,
    )
