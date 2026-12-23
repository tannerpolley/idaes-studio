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
"""Managed target solve followed by a tighter solve from the same point."""

from idaes_studio.adapters.introspect import active_bound

from .contracts import SolveTelemetry
from .verify import free_variables, residuals


def solve_stage(
    m, rt, *, options, tol, max_iter, scaled, require_duals=False, polish_only=False
):
    settings = dict(
        tol=tol,
        max_iter=max_iter,
        nlp_scaling_method="user-scaling" if scaled else "gradient-based",
    )
    settings.update(options)
    change = None

    def primary(ipopt_options):
        return rt.primary(
            m,
            options=ipopt_options,
            require_duals=require_duals,
            load_failed_iterate=True,
        )

    status = "converged" if polish_only else primary(settings)
    restoration = 0 if polish_only else rt.restoration_rows
    iterations = 0 if polish_only else rt.iterations or 0
    if status == "converged":
        before = [(v, v.value) for v in free_variables(m)]
        # The runtime also publishes the last solve's telemetry in the job record.
        previous = rt.last_row, rt.termination, rt.iterations, rt.iterate_recovered
        polished = {**settings, "tol": tol / 100}
        status = primary(polished)
        if not polish_only and status in ("failed", "infeasible"):
            for v, x in before:
                v.set_value(x, skip_validation=True)
            rt.last_row, rt.termination, rt.iterations, rt.iterate_recovered = previous
            rt.restoration_rows = restoration
            status = "converged"
        else:
            restoration += rt.restoration_rows
            iterations += rt.iterations or 0
            if status == "converged":
                change = max(
                    (
                        abs(v.value - x) / max(abs(x), 1)
                        for v, x in before
                        if x is not None
                    ),
                    default=0,
                )
    scaled_res, raw, relative, worst = residuals(m, tol)
    row = rt.last_row
    return (
        SolveTelemetry(
            status=status,
            termination=rt.termination,
            iterations=iterations,
            restoration_entered=bool(restoration),
            restoration_iterations=restoration,
            final_inf_pr=row.inf_pr if row else None,
            final_inf_du=row.inf_du if row else None,
            max_scaled_residual=scaled_res,
            max_unscaled_residual=raw,
            max_relative_residual=relative,
            worst_equation=worst,
            active_bounds=sum(active_bound(v) is not None for v in free_variables(m)),
            ipopt_options=polished if polish_only else settings,
            iterate_recovered=rt.iterate_recovered,
        ),
        change,
    )
