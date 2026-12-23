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
"""Guided recovery inside a single managed solver job."""

from pyomo.network import Arc

from idaes_studio.adapters.pipeline import _component, _precheck, own_scaling
from idaes_studio.kernel.checkpoint import capture_checkpoint

from .evidence import Evidence
from .homotopy import continue_solution, user_specs
from .initialization import initialize_units
from .scaling import apply_guarded_scaling
from .solve import solve_stage
from .verify import verify


def _initialize(m, rt, plan, hooks, evidence):
    results = None
    if "tear_warm_start" in plan.stages:
        with evidence.stage(
            "tear_warm_start", "Propagated starting values through the flowsheet."
        ) as stage:
            if not plan.units and next(m.component_data_objects(Arc), None) is not None:
                stage.tear, results = initialize_units(m, rt, plan, hooks)
            if stage.tear is None:
                stage.status = "skipped"
                stage.summary = "Stream propagation was not needed."
            elif not stage.tear.converged:
                stage.status = "failed"
                stage.summary = (
                    "Recycle estimates did not settle within the iteration limit."
                )
    if "unit_initialize" in plan.stages:
        with evidence.stage("unit_initialize", "Initialized the equipment.") as stage:
            if results is None:
                _, results = initialize_units(m, rt, plan, hooks)
            stage.units = results
            if any(r.status == "failed" for r in results):
                stage.status = "failed"
                stage.summary = (
                    "Some initialization attempts failed. Recovery continued."
                )
    return results


def run_guided(m, rt, *, plan, options, hooks, mode, require_duals):
    evidence = Evidence(rt, m, plan)
    with evidence.job() as report:
        with evidence.stage(
            "precheck",
            "Checked specifications and degrees of freedom.",
            checkpoint=False,
        ):
            _precheck(m, mode)
            user = (
                user_specs(m, plan.homotopy)
                if plan.homotopy and "solve" in plan.stages
                else []
            )
            for spec in user:
                _component(m, spec.name).fix(spec.target)
        results = _initialize(m, rt, plan, hooks, evidence)
        scaled = False
        if "scale" in plan.stages:
            with evidence.stage(
                "scale", "Adjusted equation and variable scaling."
            ) as stage, own_scaling(m):
                stage.scaling = apply_guarded_scaling(
                    m,
                    rt,
                    units=plan.units,
                    hooks=hooks,
                    use_hooks=plan.use_hooks,
                    size_limit=plan.jacobian_size_limit,
                )
                scaled = not stage.scaling.reverted
                if not scaled:
                    stage.status = "failed"
                    stage.summary = (
                        "Restored the previous scaling because conditioning worsened."
                    )
        if "solve" not in plan.stages:
            if results and not any(r.status == "ok" for r in results):
                return "failed"
            if "scale" in plan.stages and not scaled:
                return "failed"
            report.message = "Finished the requested preparation steps."
            report.status = "converged"
            return report.status
        start = capture_checkpoint(m)
        settings = dict(
            options=options,
            tol=plan.tol,
            max_iter=plan.max_iter,
            scaled=scaled,
            require_duals=require_duals,
        )
        with evidence.stage(
            "solve", "Solved the model and checked a tighter tolerance."
        ) as stage:
            stage.solve, change = solve_stage(m, rt, **settings)
            status = stage.solve.status
            checked = verify(
                m,
                plan.tol,
                solve=stage.solve,
                change=change,
                restoration_failed=status != "converged",
            )
            if not checked.passed:
                stage.status = "failed"
                stage.summary = "The solver did not find a verified solution."
                if status == "converged":
                    status = "failed"
        if status in ("failed", "infeasible") and "homotopy" in plan.stages:
            with evidence.stage(
                "homotopy",
                "Reached the target gradually from a feasible starting point.",
            ) as stage:
                previous = status
                status, final = continue_solution(
                    m, rt, plan, hooks, start, user, settings, stage
                )
                if not stage.homotopy.candidates_tried:
                    status = previous
                    stage.status = "skipped"
                    stage.summary = "No suitable starting specification was available."
                elif status != "converged":
                    stage.status = "failed"
                    stage.summary = "Gradual changes did not reach a verified target."
                else:
                    report.continuation_dependent = True
                if final is not None:
                    checked = final
        with evidence.stage(
            "verify", "Residuals and variable bounds passed.", checkpoint=False
        ) as stage:
            report.verification = checked
            if not checked.passed:
                stage.status = "failed"
                stage.summary = "The final point did not pass all solution checks."
        report.status = status
        if status == "converged":
            report.message = "The model converged and passed the solution checks."
    return report.status
