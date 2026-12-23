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
"""Turn diagnostic evidence into equipment-level findings without kernel imports."""

from collections import Counter, defaultdict
from datetime import datetime, timezone
from hashlib import sha1
import json
import re

from ..limits import (
    FIXED_OUT_OF_BOUNDS_CODE,
    fixed_limit_violation,
    format_limit_unit,
)
from .contracts import AdvisorIssue, AdvisorReport, EvidenceMetric, RemediationAction
from .mapping import owner_of, unit_label

_QUANTITY_LABELS = {
    "pressure": "Pressure",
    "enth_mol": "Molar enthalpy",
    "flow_mol": "Molar flow",
    "flow_mass": "Mass flow",
    "flow_vol": "Volumetric flow",
    "temperature": "Temperature",
    "heat_duty": "Heat duty",
    "vapor_frac": "Vapor fraction",
    "deltaP": "Pressure drop",
    "mole_frac_comp": "Mole fraction",
    "mass_frac_comp": "Mass fraction",
    "split_fraction": "Split fraction",
    "work_mechanical": "Mechanical work",
    "efficiency_isentropic": "Isentropic efficiency",
    "ratioP": "Pressure ratio",
}

_CHECKS = {
    "structural": "Model structure",
    "numerical": "Numerical checks",
    "scaling": "Scaling",
    "svd": "Singular values",
    "jacobian_cond": "Jacobian condition",
    "degeneracy": "Dependent equations",
}
_ACTIONS = {
    "flip_spec": ("Change specifications", "Adjust which quantities are fixed."),
    "relax_bound": ("Relax a bound", "Move the limiting bound outward by 25%."),
    "rescale_unit": (
        "Rescale equipment",
        "Balance the sizes of variables and equations.",
    ),
    "rescale_flowsheet": (
        "Rescale flowsheet",
        "Balance variables and equations across the flowsheet.",
    ),
    "reinitialize_unit": (
        "Initialize again",
        "Recalculate starting values for this equipment.",
    ),
}


def checks_for(depth):
    return list(_CHECKS)[:3] if depth == "quick" else list(_CHECKS)


def _metric(label, value, threshold=None):
    return EvidenceMetric(
        label=label, value=value, display=f"{value:.4g}", threshold=threshold
    )


def _refs(variables=(), equations=()):
    return [
        dict(kind=k, name=n)
        for k, names in (("variable", variables), ("equation", equations))
        for n in names
    ]


def _quantity_label(name):
    leaf = re.sub(r"\[[^\]]*\]", "", name).rsplit(".", 1)[-1]
    if leaf in _QUANTITY_LABELS:
        return _QUANTITY_LABELS[leaf]
    text = re.sub(r"\s+", " ", leaf.replace("_", " ")).strip()
    return (text[0].upper() + text[1:]) if text else "Input"


def build_advice(report, projection, document, latest_recovery, depth):
    rev, seq = projection.rev, projection.state_seq
    variables = {v.name.removeprefix("fs."): v for v in projection.variables}
    issues, global_actions = [], []

    def owner(name):
        return owner_of(name, projection.topology)

    def identifier(kind, data):
        raw = json.dumps([kind, data, rev, seq], sort_keys=True)
        return sha1(raw.encode(), usedforsecurity=False).hexdigest()[:12]

    def action(kind, **params):
        title, description = _ACTIONS[kind]
        edit = kind in ("flip_spec", "relax_bound")
        return RemediationAction(
            action_id=identifier(kind, params),
            kind=kind,
            title=title,
            description=description,
            params=dict(kind=kind, **params),
            risk="changes_specs" if edit else "safe",
            requires_confirmation=edit,
            rollback="undo" if edit else "snapshot",
        )

    def equipment(unit, *kinds):
        return [action(k, unit_id=unit) for k in kinds] if unit else []

    def add(
        kind,
        title,
        explanation,
        location=(None, None),
        *,
        severity="warning",
        refs=(),
        evidence=(),
        actions=(),
        related=(),
    ):
        unit, arc = location
        block = document.units.get(unit)
        type_id = block.type_id if block else None
        issues.append(
            AdvisorIssue(
                issue_id=identifier(kind, [location, refs, title, len(issues)]),
                kind=kind,
                severity=severity,
                unit_id=unit,
                arc_id=arc,
                unit_type_id=type_id,
                equipment_label=unit_label(unit, type_id),
                title=title,
                explanation=explanation,
                refs=refs,
                evidence=evidence,
                actions=actions,
                related_unit_ids=related,
            )
        )

    def owners(names):
        counts = Counter(owner(n) for n in names)
        units = [u for (u, _), _count in counts.most_common() if u]
        if units:
            return (units[0], None), units[1:]
        return next(((None, a) for _, a in counts if a), (None, None)), []

    specs = [
        s.target.removeprefix("fs.")
        for s in document.specs
        if s.op == "set_spec" and s.fixed
    ]
    free = {n: v for n, v in variables.items() if not v.fixed and v.value is not None}
    dm = report.dm
    over = dm.overconstrained if dm else []
    under = dm.underconstrained if dm else []

    def candidates(block, excess):
        if excess:
            units = {owner(n)[0] for n in block.variables + block.equations} - {None}
            return [n for n in specs if owner(n)[0] in units]
        return [
            n
            for raw in block.variables
            if (n := raw.removeprefix("fs.")) in free and owner(n)[0]
        ]

    def flips(names, excess, partners=()):
        result = []
        for name in names[:3]:
            partner = min(partners, key=lambda n: owner(n) != owner(name), default=None)
            release, fix = (name, partner) if excess else (partner, name)
            result.append(
                action(
                    "flip_spec",
                    unfix_target=release,
                    fix_target=fix,
                    fix_value=free[fix].value if fix else None,
                    units=free[fix].units if fix else None,
                )
            )
        return result

    if report.dof:
        excess = report.dof < 0
        add(
            "dof_over" if excess else "dof_under",
            "Too many specifications" if excess else "Missing specifications",
            "Release a fixed quantity."
            if excess
            else "Fix an independent quantity at a known value.",
            severity="critical",
            evidence=[_metric("Degrees of freedom", report.dof)],
            actions=flips(specs if excess else list(free), excess),
        )

    for excess, blocks, opposite in ((True, over, under), (False, under, over)):
        partners = (
            [n for b in opposite for n in candidates(b, not excess)]
            if report.dof == 0
            else []
        )
        for b in blocks:
            loc, related = owners(b.variables + b.equations)
            choices = candidates(b, excess)
            add(
                "structural_singular",
                "Too many equations" if excess else "Too few equations",
                "These equations compete for the same variables."
                if excess
                else "The equations leave some variables undetermined.",
                loc,
                severity="critical",
                related=related,
                refs=_refs(b.variables, b.equations),
                evidence=[
                    _metric("Variables", len(b.variables)),
                    _metric("Equations", len(b.equations)),
                ],
                actions=flips(choices, excess, partners)
                if report.dof or partners
                else [],
            )

    if report.svd:
        for b in report.svd.near_singular:
            loc, related = owners(b.variables + b.equations)
            values = report.svd.singular_values
            add(
                "near_singular",
                "Nearly dependent equations",
                "Small changes in inputs may cause large changes in results.",
                loc,
                related=related,
                refs=_refs(b.variables, b.equations),
                evidence=[_metric("Smallest singular value", min(values), "1e-6")]
                if values
                else [],
                actions=equipment(loc[0], "rescale_unit", "reinitialize_unit"),
            )
    for group in report.degeneracy_sets:
        loc, related = owners(group.equations)
        metrics = [_metric("Equations", len(group.equations))]
        if group.multipliers:
            metrics.append(
                _metric("Largest multiplier", max(map(abs, group.multipliers.values())))
            )
        add(
            "degenerate_equations",
            "Dependent equations",
            "Check for duplicate or redundant relationships.",
            loc,
            severity="critical",
            related=related,
            refs=_refs(equations=group.equations),
            evidence=metrics,
        )

    def grouped(items):
        groups = defaultdict(list)
        for item in items:
            groups[owner(item.name)].append(item)
        return groups

    affected = set()
    residuals = defaultdict(list)
    if report.scaling:
        for kind, items, axis in (
            ("variable", report.scaling.badly_scaled_variables, "Column"),
            ("equation", report.scaling.badly_scaled_constraints, "Row"),
        ):
            for loc, group in grouped(items).items():
                if loc[0]:
                    affected.add(loc[0])
                worst = max(
                    group,
                    key=lambda x: max(
                        x.value, 1 / x.value if x.value else float("inf")
                    ),
                )
                add(
                    "badly_scaled_" + kind,
                    f"Poorly scaled {kind}s",
                    "Uneven scaling can make the solver overlook important changes.",
                    loc,
                    refs=[dict(kind=kind, name=x.name) for x in group],
                    evidence=[_metric(axis + " norm", worst.value, "1e-4 to 1e4")],
                    actions=equipment(loc[0], "rescale_unit"),
                )
        if len(affected) >= 3:
            global_actions.append(action("rescale_flowsheet"))
        for item in report.scaling.large_residuals:
            residuals[owner(item.name)].append((abs(item.value), item.name))

    variables_by_name = {v.name: v for v in projection.variables}
    oob_vars = []
    seen_oob = set()
    for warning in report.warnings:
        if warning.code != FIXED_OUT_OF_BOUNDS_CODE:
            continue
        for name in warning.components:
            v = variables_by_name.get(name) or variables.get(name.removeprefix("fs."))
            if v is None or v.name in seen_oob:
                continue
            seen_oob.add(v.name)
            oob_vars.append(v)

    for v in oob_vars:
        if not v.fixed or v.value is None:
            continue
        violation = fixed_limit_violation(v.value, v.lb, v.ub)
        if violation is None:
            continue
        u = format_limit_unit(v.units)
        val_str = f"{violation.value:.12g}{u}"
        lim_str = f"{violation.limit:.12g}{u}"
        lb, ub = violation.lower, violation.upper
        consistent_bounds = lb is None or ub is None or lb <= ub
        if not consistent_bounds:
            explanation = (
                f"Fixed at {val_str}, {violation.side} the {violation.kind} limit of {lim_str}. "
                f"The lower limit ({lb:.12g}{u}) exceeds the upper limit ({ub:.12g}{u}); "
                "adjust the variable bounds before setting a value."
            )
        elif lb is not None and ub is not None:
            explanation = (
                f"Fixed at {val_str}, {violation.side} the {violation.kind} limit of {lim_str}. "
                f"Enter a value between {lb:.12g}{u} and {ub:.12g}{u} in Calculation Parameters."
            )
        elif violation.kind == "lower":
            explanation = (
                f"Fixed at {val_str}, below the lower limit of {lim_str}. "
                f"Enter a value of at least {lim_str} in Calculation Parameters."
            )
        else:
            explanation = (
                f"Fixed at {val_str}, above the upper limit of {lim_str}. "
                f"Enter a value of at most {lim_str} in Calculation Parameters."
            )
        evidence = [
            EvidenceMetric(
                label="Fixed value",
                value=violation.value,
                display=val_str,
                threshold=f"{'Lower' if violation.kind == 'lower' else 'Upper'} limit {lim_str}",
            )
        ]
        if lb is not None and ub is not None and lb <= ub:
            evidence.append(
                EvidenceMetric(
                    label="Valid range",
                    value=None,
                    display=f"{lb:.12g}{u} to {ub:.12g}{u}",
                    threshold=None,
                )
            )
        actions = []
        if consistent_bounds and not (
            violation.side == "below" and violation.limit == 0
        ):
            params = dict(
                unfix_target=None,
                fix_target=v.name.removeprefix("fs."),
                fix_value=violation.limit,
                units=None,
            )
            actions.append(
                RemediationAction(
                    action_id=identifier("flip_spec", params),
                    kind="flip_spec",
                    title=f"Set to {violation.kind} limit",
                    description=(
                        f"Set this specification to {lim_str}, "
                        "or edit it to another value in Calculation Parameters."
                    ),
                    params=dict(kind="flip_spec", **params),
                    risk="changes_specs",
                    requires_confirmation=True,
                    rollback="undo",
                )
            )
        add(
            "fixed_out_of_bounds",
            f"{_quantity_label(v.name)} fixed {violation.side} {violation.kind} limit",
            explanation,
            owner(v.name),
            severity="critical",
            refs=_refs(variables=[v.name]),
            evidence=evidence,
            actions=actions,
        )

    for loc, group in grouped(
        v for v in variables.values() if v.active_bound and not v.fixed
    ).items():
        actions, metrics = [], []
        for v in group:
            for side in ("lb", "ub"):
                bound = getattr(v, side)
                if v.active_bound not in (side, "both") or bound is None:
                    continue
                if v.value is not None:
                    metrics.append(
                        _metric(
                            "Lower limit" if side == "lb" else "Upper limit",
                            v.value,
                            f"{bound:.4g}",
                        )
                    )
                if not bound or (
                    side == "ub"
                    and bound == 1
                    and any(
                        t in v.name
                        for t in ("mole_frac", "mass_frac", "split_fraction")
                    )
                ):
                    continue
                actions.append(
                    action(
                        "relax_bound",
                        target=v.name.removeprefix("fs."),
                        side=side,
                        current=bound,
                        proposed=bound + (-0.25 if side == "lb" else 0.25) * abs(bound),
                        units=v.units,
                    )
                )
        add(
            "at_bound",
            "Variables at their limits",
            "Check that the limits reflect the intended operating range.",
            loc,
            refs=_refs([v.name for v in group]),
            evidence=metrics,
            actions=actions,
        )

    for overlays, suffix in (
        (report.unit_overlays, ""),
        (report.arc_overlays, "_expanded"),
    ):
        for key, overlay in overlays.items():
            if overlay.max_residual is not None and overlay.max_residual > 1e-6:
                residuals[owner(key + suffix)].append((overlay.max_residual, None))
    for loc, entries in residuals.items():
        add(
            "large_residual",
            "Equations out of balance",
            "Check starting values and material or energy balances.",
            loc,
            evidence=[_metric("Largest residual", max(v for v, _ in entries))],
            refs=_refs(equations=[n for _, n in entries if n]),
            actions=equipment(loc[0], "reinitialize_unit"),
        )

    latest = None
    # Publishing a completed job advances the sequence after the report is written.
    if (
        latest_recovery
        and latest_recovery.rev == rev
        and seq in (latest_recovery.state_seq, latest_recovery.state_seq + 1)
    ):
        latest = latest_recovery.job_id
        for stage in latest_recovery.stages:
            for unit in stage.units:
                if unit.status == "failed":
                    add(
                        "initialization_failed",
                        "Initialization failed",
                        "Check the inlet conditions and starting values.",
                        (unit.unit_id, None),
                        evidence=[
                            EvidenceMetric(
                                label="Method", display=unit.method.replace("_", " ")
                            )
                        ],
                        actions=equipment(unit.unit_id, "reinitialize_unit"),
                    )
            solve = stage.solve
            if solve and solve.status != "converged":
                reason = (
                    re.sub(
                        r"(?<=[a-z])(?=[A-Z])", " ", solve.termination or solve.status
                    )
                    .replace("_", " ")
                    .lower()
                )
                metrics = [
                    EvidenceMetric(label="Termination", display=reason),
                    _metric("Restoration iterations", solve.restoration_iterations),
                ]
                if solve.final_inf_pr is not None:
                    metrics.append(_metric("Final infeasibility", solve.final_inf_pr))
                add(
                    "solver_failure",
                    "Solver stopped",
                    "The solver did not find a feasible solution at this stage.",
                    severity="critical",
                    evidence=metrics,
                    actions=[action("rescale_flowsheet")],
                )
    for item in report.known_benign:
        loc, related = owners(item.components)
        add(
            "known_benign",
            "Expected diagnostic",
            "This known condition does not require corrective action.",
            loc,
            severity="info",
            related=related,
            refs=[
                dict(
                    kind="variable"
                    if n.removeprefix("fs.") in variables
                    else "equation",
                    name=n,
                )
                for n in item.components
            ],
        )

    issues.sort(
        key=lambda i: (
            ("critical", "warning", "info").index(i.severity),
            i.equipment_label,
        )
    )
    checks = checks_for(depth)
    failed = {
        w.code.removesuffix("_failed")
        for w in report.warnings
        if w.code.endswith("_failed")
    }
    return AdvisorReport(
        rev=rev,
        state_seq=seq,
        struct_hash=projection.struct_hash,
        generated_at=datetime.now(timezone.utc),
        depth=depth,
        stale_while_running=projection.stale_while_running,
        dof=report.dof,
        condition_number=report.jacobian.condition_number if report.jacobian else None,
        summary=f"{len(issues)} findings, including {sum(i.severity == 'critical' for i in issues)} critical.",
        issues=issues,
        flowsheet_actions=global_actions,
        checks_run=[_CHECKS[c] for c in checks],
        checks_failed=[_CHECKS[c] for c in checks if c in failed],
        latest_recovery_job=latest,
    )
