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

from pyomo.contrib.incidence_analysis import IncidenceGraphInterface
import pyomo.environ as pyo
from pyomo.network import Arc

from idaes.core.scaling.util import jacobian_cond
from idaes.core.util.diagnostics_tools import (
    DiagnosticsToolbox,
    SVDToolbox,
    DegeneracyHunter,
)
from idaes.core.util.diagnostics_tools.utils import vars_violating_bounds
from idaes.core.util.model_statistics import greybox_block_set
from idaes.studio.contracts.diagnostics import (
    DegeneracySet,
    DiagnosticsReport,
    DmBlock,
    DmPartitionSummary,
    JacobianConditionSummary,
    KnownBenignItem,
    SvdSummary,
    UnitDiagnosticOverlay,
    UnsupportedBlockItem,
    WarningItem,
)
from .introspect import active_bound, equation_values, model_dof


def dm_partition(model):
    """Partition the equality graph independently of the net degrees of freedom."""
    graph = IncidenceGraphInterface(model, include_inequality=False)
    variables, equations = graph.dulmage_mendelsohn()

    def blocks(vs, cs):
        vblocks, cblocks = graph.get_connected_components(vs, cs)
        return [
            DmBlock(
                variables=[v.name for v in vblock], equations=[c.name for c in cblock]
            )
            for vblock, cblock in zip(vblocks, cblocks)
        ]

    square = blocks(variables.square, equations.square)
    return DmPartitionSummary(
        underconstrained=blocks(
            variables.unmatched + variables.underconstrained, equations.underconstrained
        ),
        overconstrained=blocks(
            variables.overconstrained, equations.overconstrained + equations.unmatched
        ),
        square=square,
        well_constrained=square,
    )


def _overlays(model, report):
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


def _numerical(model, toolbox, report):
    warnings, _ = toolbox._collect_numerical_warnings()
    for message in warnings:
        if "at or outside bounds" not in message:
            report.warnings.append(WarningItem(code="numerical", message=message))
            continue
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


def run_diagnostics(m, scope="model", checks=("structural", "numerical"), options=None):
    """Return an S0 DiagnosticsReport. A failed check leaves other evidence intact."""
    options = options or {}
    model = m if scope == "model" else m.find_component(scope)
    if model is None:
        raise ValueError(f"Unknown diagnostics scope {scope!r}")
    report = DiagnosticsReport(dof=model_dof(model))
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
    toolbox = DiagnosticsToolbox(model)
    if "structural" in checks or "dm" in checks or "dm_partition" in checks:
        report.dm = dm_partition(model)
    for check in checks:
        try:
            if check == "structural":
                warnings, _ = toolbox._collect_structural_warnings()
                report.warnings.extend(
                    WarningItem(code="structural", message=w) for w in warnings
                )
            elif check == "numerical":
                _numerical(model, toolbox, report)
            elif check == "svd":
                report.svd = _svd(model, options)
            elif check in ("jacobian", "jacobian_cond"):
                report.jacobian = _jacobian(model, options.get("scaled", True))
            elif check in ("degeneracy", "degeneracy_hunter"):
                report.degeneracy_sets.extend(_degeneracy(model))
            elif check not in ("dm", "dm_partition"):
                raise ValueError(f"Unknown check {check!r}")
        except Exception as error:
            report.warnings.append(
                WarningItem(
                    code=f"{check}_failed", message=f"{type(error).__name__}: {error}"
                )
            )
    _overlays(model, report)
    return report
