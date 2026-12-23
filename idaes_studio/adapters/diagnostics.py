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
"""Structured diagnostics for the Studio kernel, using IDAES and Pyomo APIs."""

import math

from pyomo.common.modeling import unique_component_name
from pyomo.contrib.incidence_analysis.connected import get_independent_submatrices
from pyomo.contrib.incidence_analysis.dulmage_mendelsohn import dulmage_mendelsohn
from pyomo.contrib.pynumero.exceptions import PyNumeroEvaluationError
from pyomo.contrib.pynumero.interfaces.pyomo_nlp import PyomoNLP
import pyomo.environ as pyo
from pyomo.network import Arc
from pyomo.util.subsystems import create_subsystem_block
from scipy.sparse import coo_matrix

from idaes.core.scaling.util import jacobian_cond
from idaes.core.util.diagnostics_tools import (
    DiagnosticsToolbox,
    SVDToolbox,
    DegeneracyHunter,
)
from idaes.core.util.diagnostics_tools.utils import vars_violating_bounds
from idaes.core.util.model_statistics import greybox_block_set, large_residuals_set
from idaes.core.util.scaling import (
    extreme_jacobian_columns,
    extreme_jacobian_rows,
    get_jacobian,
)
from idaes_studio.contracts.diagnostics import (
    DegeneracySet,
    DiagnosticsReport,
    DmBlock,
    DmPartitionSummary,
    JacobianConditionSummary,
    KnownBenignItem,
    PropertyCheck,
    ScaledItem,
    ScalingSummary,
    SvdSummary,
    UnitDiagnosticOverlay,
    UnsupportedBlockItem,
    WarningItem,
)
from idaes_studio.databank.epcsaft_store import evaluation_error
from idaes_studio.limits import (
    FIXED_OUT_OF_BOUNDS_CODE,
    fixed_limit_violation,
    format_limit_warning,
)

from .introspect import (
    _number,
    _units,
    active_bound,
    equality_incidence,
    equation_values,
    model_dof,
)

_DERIVATIVE_CHECKS = {
    "numerical",
    "scaling",
    "svd",
    "jacobian",
    "jacobian_cond",
    "degeneracy",
    "degeneracy_hunter",
}
_MAX_UNDEFINED = 10


def dm_partition(model):
    """Partition the equality graph independently of the net degrees of freedom."""
    inc = equality_incidence(model)
    eqs = [con for con, _ in inc]
    var_to_col = {}
    free_vars = []
    rows, cols = [], []
    for r, (_, vs) in enumerate(inc):
        for var in vs:
            if var.fixed:
                continue
            vid = id(var)
            col = var_to_col.get(vid)
            if col is None:
                col = len(free_vars)
                var_to_col[vid] = col
                free_vars.append(var)
            rows.append(r)
            cols.append(col)

    if not eqs and not free_vars:
        return DmPartitionSummary(
            underconstrained=[], overconstrained=[], square=[], well_constrained=[]
        )

    mat = coo_matrix(([1] * len(rows), (rows, cols)), shape=(len(eqs), len(free_vars)))
    row_p, col_p = dulmage_mendelsohn(mat)
    csc = mat.tocsc()

    def blocks(col_indices, row_indices):
        if not col_indices and not row_indices:
            return []
        if not row_indices:
            return [DmBlock(variables=[free_vars[j].name], equations=[]) for j in col_indices]
        if not col_indices:
            return [DmBlock(variables=[], equations=[eqs[i].name]) for i in row_indices]
        sub = csc[row_indices, :][:, col_indices]
        r_blocks, c_blocks = get_independent_submatrices(sub)
        out = []
        for rb, cb in zip(r_blocks, c_blocks):
            out.append(
                DmBlock(
                    variables=[free_vars[col_indices[j]].name for j in cb],
                    equations=[eqs[row_indices[i]].name for i in rb],
                )
            )
        return out

    square = blocks(list(col_p.square), list(row_p.square))
    return DmPartitionSummary(
        underconstrained=blocks(
            list(col_p.unmatched) + list(col_p.underconstrained),
            list(row_p.underconstrained),
        ),
        overconstrained=blocks(
            list(col_p.overconstrained),
            list(row_p.overconstrained) + list(row_p.unmatched),
        ),
        square=square,
        well_constrained=square,
    )


def _overlays(model, report, residuals=None):
    fs = getattr(model.model(), "fs", model.model())
    prefix = "" if fs is fs.model() else fs.name + "."
    expanded = {
        a.expanded_block.local_name: a.local_name
        for a in fs.component_data_objects(Arc, descend_into=False)
        if a.expanded_block is not None
    }

    def owner(name):
        if not name.startswith(prefix):
            return None
        key, sep, _ = name[len(prefix) :].partition(".")
        if not sep:
            return None
        if key in expanded:
            return report.arc_overlays.setdefault(
                expanded[key], UnitDiagnosticOverlay()
            )
        return report.unit_overlays.setdefault(key, UnitDiagnosticOverlay())

    if report.dm:
        for field, blocks in (
            ("uc", report.dm.underconstrained),
            ("oc", report.dm.overconstrained),
        ):
            for block in blocks:
                for name in block.variables + block.equations:
                    overlay = owner(name)
                    if overlay is not None:
                        getattr(overlay, field).append(name)
    for var in model.component_data_objects(pyo.Var, active=True):
        if active_bound(var):
            overlay = owner(var.name)
            if overlay is not None:
                overlay.active_bounds.append(var.name)
    if residuals is not None:
        for name, residual in residuals.items():
            overlay = owner(name)
            if overlay is not None:
                overlay.max_residual = max(overlay.max_residual or 0, residual)
    else:
        for con in model.component_data_objects(pyo.Constraint, active=True):
            residual = equation_values(con)[-1]
            if residual is not None:
                overlay = owner(con.name)
                if overlay is not None:
                    overlay.max_residual = max(overlay.max_residual or 0, residual)


def _vapor_only_dew(var):
    # Never excuse a real bound violation or a condensable component.
    if (
        var.parent_component().local_name != "_mole_frac_tdew"
        or var.value != 0
        or var.lb != 0
    ):
        return False
    idx = var.index()
    if not isinstance(idx, tuple) or len(idx) != 3:
        return False
    state = var.parent_block()
    phases = getattr(state, "phase_component_set", ())
    p1, p2, comp = idx
    for vap, liq in ((p1, p2), (p2, p1)):
        if (vap, comp) in phases and (liq, comp) not in phases:
            return (
                state.params.get_phase(vap).is_vapor_phase()
                and state.params.get_phase(liq).is_liquid_phase()
            )
    return False


def _derivatives_undefined(model):
    """Evaluate the model that IDAES will evaluate, objective included."""
    objective = None
    try:
        objectives = model.component_data_objects(pyo.Objective, active=True)
        if next(objectives, None) is None:
            objective = pyo.Objective(expr=0)
            model.add_component(unique_component_name(model, "objective"), objective)
        nlp = PyomoNLP(model)
        # ASL ends the process if the Jacobian comes first and is undefined.
        nlp.evaluate_constraints()
        nlp.evaluate_jacobian()
    except PyNumeroEvaluationError:
        return True
    except Exception:
        # Not a derivative problem. The requested checks meet and report it.
        return False
    finally:
        if objective is not None:
            model.del_component(objective)
    return False


def _undefined_equations(model):
    """Name equations with undefined derivatives, and say if the list is complete.

    Name the objective only when the equations alone can be evaluated.

    Return None when derivatives are available.
    """
    if not _derivatives_undefined(model):
        return None
    constraints = list(model.component_data_objects(pyo.Constraint, active=True))
    if not _derivatives_undefined(create_subsystem_block(constraints)):
        objectives = model.component_data_objects(pyo.Objective, active=True)
        return [o.name for o in objectives], True
    names, failing = [], [constraints]
    # Depth first, so the limit also bounds the number of evaluations.
    while failing and len(names) < _MAX_UNDEFINED:
        part = failing.pop()
        if len(part) == 1:
            names.append(part[0].name)
            continue
        half = len(part) // 2
        failing.extend(
            p
            for p in (part[half:], part[:half])
            if _derivatives_undefined(create_subsystem_block(p))
        )
    return names, not failing


def _bounds(model, toolbox, report):
    issues = []
    for var in vars_violating_bounds(
        model, toolbox.config.variable_bounds_violation_tolerance
    ):
        if _vapor_only_dew(var):
            report.known_benign.append(
                KnownBenignItem(
                    code="vapor_only_dew",
                    message=f"{var.name} at lower bound",
                    components=[var.name],
                    reason="A vapor-only component has zero liquid mole fraction at the dew point.",
                )
            )
        else:
            issues.append(var.name)
    if issues:
        report.warnings.append(
            WarningItem(
                code="bounds",
                components=issues,
                message=f"{len(issues)} variables at or outside bounds",
            )
        )


def _numerical(model, toolbox, report):
    warnings, _ = toolbox._collect_numerical_warnings()
    for message in warnings:
        if "at or outside bounds" not in message:
            report.warnings.append(WarningItem(code="numerical", message=message))
            continue
        _bounds(model, toolbox, report)


def _without_derivatives(check, model, toolbox, report):
    """Run the part of a check that needs no derivatives, and say what is missing."""
    message = "Not run"
    if check == "numerical":
        _bounds(model, toolbox, report)
        tol = toolbox.config.constraint_residual_tolerance
        count = len(large_residuals_set(model, tol=tol))
        if count:
            report.warnings.append(
                WarningItem(
                    code="numerical",
                    message=f"WARNING: {count} Constraint{'s' if count > 1 else ''} "
                    f"with large residuals (>{tol:.1E})",
                )
            )
        message = "Only residuals and bounds were checked"
    elif check == "scaling":
        report.scaling = _scaling(model, derivatives=False)
        message = "Only residuals were checked"
    report.warnings.append(
        WarningItem(
            code=f"{check}_failed",
            message=f"{message}: derivatives are undefined at the current values.",
        )
    )


def _svd(model, options):
    svd = SVDToolbox(
        model,
        number_of_smallest_singular_values=options.get(
            "number_of_smallest_singular_values"
        ),
    )
    svd.run_svd_analysis()
    result = SvdSummary(singular_values=svd.s.tolist())
    cutoff = svd.config.size_cutoff_in_singular_vector
    for i, value in enumerate(svd.s):
        if value < svd.config.singular_value_tolerance:
            result.near_singular.append(
                DmBlock(
                    variables=[
                        v.name
                        for v, coeff in zip(svd.nlp.get_pyomo_variables(), svd.v[:, i])
                        if abs(coeff) > cutoff
                    ],
                    equations=[
                        c.name
                        for c, coeff in zip(
                            svd.nlp.get_pyomo_equality_constraints(), svd.u[:, i]
                        )
                        if abs(coeff) > cutoff
                    ],
                )
            )
    return result


def _jacobian(model, scaled):
    try:
        condition = jacobian_cond(model, scaled=scaled)
    except RuntimeError as error:
        if "singular" not in str(error).lower():
            raise
        condition = math.inf
    singular = not math.isfinite(condition)
    return JacobianConditionSummary(
        condition_number=None if singular else condition,
        scaled=scaled,
        singular=singular,
    )


def _degeneracy(model):
    hunter = DegeneracyHunter(model, solver="cbc")
    hunter.find_irreducible_degenerate_sets()
    # The hunter can find the same support with different normalizations.
    seen = set()
    for ids in hunter.irreducible_degenerate_sets:
        multipliers = {c.name: weight for c, weight in ids.items()}
        support = frozenset(multipliers)
        if support not in seen:
            seen.add(support)
            yield DegeneracySet(equations=list(multipliers), multipliers=multipliers)


def _scaling(model, derivatives=True):
    def worst(items, residual=False):
        def severity(pair):
            value = abs(pair[0])
            return value if residual else max(value, 1 / value if value else math.inf)

        return [
            ScaledItem(name=component.name, value=value)
            for value, component in sorted(items, key=severity, reverse=True)[:50]
        ]

    columns = rows = ()
    if derivatives:
        jac, nlp = get_jacobian(model, scaled=True)
        limits = dict(scaled=True, large=1e4, small=1e-4, jac=jac, nlp=nlp)
        columns = extreme_jacobian_columns(model, **limits)
        rows = extreme_jacobian_rows(model, **limits)
    residuals = large_residuals_set(model, tol=1e-5, return_residual_values=True)
    return ScalingSummary(
        badly_scaled_variables=worst(columns),
        badly_scaled_constraints=worst(rows),
        large_residuals=worst(
            ((v, c) for c, v in residuals.items() if v is not None), residual=True
        ),
    )


def _fixed_limit_warnings(model, report):
    for var in model.component_data_objects(pyo.Var, active=True):
        if not var.fixed:
            continue
        value = _number(var)
        if value is None:
            continue
        lb, ub = var.bounds
        violation = fixed_limit_violation(value, _number(lb), _number(ub))
        if violation is None:
            continue
        report.warnings.append(
            WarningItem(
                code=FIXED_OUT_OF_BOUNDS_CODE,
                components=[var.name],
                message=format_limit_warning(var.name, violation, _units(var)),
            )
        )


def run_diagnostics(
    m, scope="model", checks=("structural", "numerical"), options=None, residuals=None
):
    """Return an S0 DiagnosticsReport. A failed check leaves other evidence intact."""
    options = options or {}
    model = m if scope == "model" else m.find_component(scope)
    if model is None:
        raise ValueError(f"Unknown diagnostics scope {scope!r}")
    report = DiagnosticsReport(dof=model_dof(model))
    _fixed_limit_warnings(model, report)
    for block in greybox_block_set(model):
        cls = block.ctype
        report.unsupported.append(
            UnsupportedBlockItem(
                name=block.name,
                type_id=f"{cls.__module__}:{cls.__qualname__}",
                reason="IDAES DiagnosticsToolbox does not support external grey-box models.",
            )
        )
    if report.unsupported:
        return report
    toolbox = (
        DiagnosticsToolbox(model)
        if any(c in checks for c in ("structural", "numerical"))
        else None
    )
    if "structural" in checks or "dm" in checks or "dm_partition" in checks:
        report.dm = dm_partition(model)
    # PyNumero ends the process when a property function fails.
    failure = evaluation_error(model, derivatives=True)
    undefined = (
        _undefined_equations(model)
        if not failure and _DERIVATIVE_CHECKS.intersection(checks)
        else None
    )
    if undefined:
        names, complete = undefined
        message = (
            "Derivatives are undefined at the current values, "
            "so checks that need them did not run."
        )
        if not complete:
            message += f" Only the first {len(names)} equations are listed."
        report.warnings.append(
            WarningItem(
                code="undefined_derivatives",
                message=message,
                components=names,
            )
        )
    for check in checks:
        try:
            if failure and check in _DERIVATIVE_CHECKS:
                report.warnings.append(
                    WarningItem(code=f"{check}_failed", message=failure)
                )
            elif undefined and check in _DERIVATIVE_CHECKS:
                _without_derivatives(check, model, toolbox, report)
            elif check == "structural":
                warnings, _ = toolbox._collect_structural_warnings()
                report.warnings.extend(
                    WarningItem(code="structural", message=w) for w in warnings
                )
            elif check == "numerical":
                _numerical(model, toolbox, report)
            elif check == "scaling":
                report.scaling = _scaling(model)
            elif check == "svd":
                report.svd = _svd(model, options)
            elif check in ("jacobian", "jacobian_cond"):
                report.jacobian = _jacobian(model, options.get("scaled", True))
            elif check in ("degeneracy", "degeneracy_hunter"):
                report.degeneracy_sets.extend(_degeneracy(model))
            elif check == "property_reference":
                from idaes_studio.databank.epcsaft_store import check_states

                report.property_checks = [
                    PropertyCheck(**row) for row in check_states(model)
                ]
                if not report.property_checks:
                    report.warnings.append(
                        WarningItem(
                            code="property_reference",
                            message="No equipment uses an ePC-SAFT package yet. "
                            "Edit the package that your equipment uses and "
                            "choose ePC-SAFT.",
                        )
                    )
            elif check not in ("dm", "dm_partition"):
                raise ValueError(f"Unknown check {check!r}")
        except Exception as error:
            report.warnings.append(
                WarningItem(
                    code=f"{check}_failed", message=f"{type(error).__name__}: {error}"
                )
            )
    _overlays(model, report, residuals=residuals)
    return report
