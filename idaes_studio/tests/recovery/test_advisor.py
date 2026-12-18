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
"""Advisor mapping, evidence and action safety."""

import re

import pytest

from idaes_studio.contracts.diagnostics import DiagnosticsReport, ModelProjection
from idaes_studio.recovery.advisor import build_advice
from idaes_studio.recovery.contracts import RecoveryReport
from idaes_studio.workspace import FlowsheetDocument


@pytest.mark.unit
def test_equipment_findings():
    units = {
        k: dict(type_id="models:StoichiometricReactor") for k in ("R1", "R2", "R3")
    }
    doc = FlowsheetDocument(
        units=units,
        specs=[
            dict(target="R2.feed_rate", value=1),
            dict(target="R1.feed_rate", value=2),
        ],
    )
    variables = [dict(name="fs.R1.flow_rate", fixed=False, value=3, units="mol/s")]
    for name, side, value in [
        ("mole_frac_A", "ub", 1),
        ("mass_frac", "ub", 1),
        ("split_fraction", "ub", 1),
        ("x", "lb", 0),
        ("y", "lb", -4),
        ("z", "ub", 8),
    ]:
        variables.append(
            dict(
                name="fs.R1." + name,
                value=value,
                fixed=False,
                active_bound=side,
                **{side: value},
            )
        )
    view = ModelProjection(
        rev=2,
        state_seq=3,
        struct_hash="hash",
        dof=0,
        variables=variables,
        topology=dict(units=units, arcs={"a": {}}),
    )
    report = DiagnosticsReport(
        dof=0,
        dm=dict(
            overconstrained=[dict(equations=["fs.R1.eq", "fs.R2.eq", "fs.R1.eq2"])],
            underconstrained=[dict(variables=["fs.R1.flow_rate"])],
        ),
        scaling=dict(
            badly_scaled_variables=[dict(name=f"fs.{u}.x", value=1e6) for u in units],
            badly_scaled_constraints=[dict(name="fs.a_expanded.flow_eq", value=1e-8)],
            large_residuals=[dict(name="fs.outer.balance", value=0.7)],
        ),
        unit_overlays={"R1": dict(max_residual=0.01)},
        svd=dict(singular_values=[1e-9], near_singular=[dict(variables=["fs.R3.x"])]),
        degeneracy_sets=[dict(equations=["fs.R1.eq"], multipliers={"fs.R1.eq": -3})],
        known_benign=[
            dict(
                code="known",
                message="fs.R1.mole_frac",
                reason="known_reason",
                components=["fs.R1.x"],
            )
        ],
        warnings=[dict(code="jacobian_cond_failed", message="fs.R1.y")],
    )
    recovery = RecoveryReport(
        job_id="j",
        rev=2,
        state_seq=3,
        struct_hash="hash",
        started_at="2026-01-01T00:00:00Z",
        plan={},
        status="failed",
        message="failed",
        evidence=dict(job_dir="j", pre_snapshot="p", ipopt_log="l", trace="t"),
        stages=[
            dict(
                id="unit_initialize",
                status="failed",
                summary="",
                units=[
                    dict(unit_id="R2", method="default_initializer", status="failed")
                ],
            ),
            dict(
                id="solve",
                status="failed",
                summary="",
                solve=dict(
                    status="failed",
                    termination="max_iterations",
                    restoration_iterations=4,
                    final_inf_pr=0.3,
                ),
            ),
        ],
    )
    result = build_advice(report, view, doc, recovery, "full")
    assert result.checks_failed == ["Jacobian condition"]
    order = [
        (("critical", "warning", "info").index(i.severity), i.equipment_label)
        for i in result.issues
    ]
    assert order == sorted(order)
    visible = [result.summary, *result.checks_run, *result.checks_failed]
    for issue in result.issues:
        visible.extend(
            [issue.title, issue.explanation, *(a.title for a in issue.actions)]
        )
    assert not re.search(r"fs\.|_", " ".join(visible))
    by_kind = {i.kind: i for i in result.issues}
    assert by_kind["badly_scaled_equation"].arc_id == "a"
    assert {i.equipment_label for i in result.issues if i.kind == "large_residual"} == {
        "Flowsheet",
        "Stoichiometric Reactor R1",
    }
    assert by_kind["degenerate_equations"].evidence[-1].value == 3
    assert by_kind["solver_failure"].evidence[-1].value == 0.3
    assert by_kind["initialization_failed"].unit_id == "R2"
    assert by_kind["near_singular"].actions[1].kind == "reinitialize_unit"
    assert result.flowsheet_actions[0].kind == "rescale_flowsheet"
    bound = by_kind["at_bound"].actions
    assert [(a.params.target, a.params.proposed) for a in bound] == [
        ("R1.y", -5),
        ("R1.z", 10),
    ]
    assert all(a.requires_confirmation and a.risk == "changes_specs" for a in bound)
    oc, uc = [i for i in result.issues if i.kind == "structural_singular"]
    assert oc.unit_id == "R1" and oc.related_unit_ids == ["R2"]
    assert uc.actions[0].params.unfix_target == "R1.feed_rate"
    assert all(
        a.params.fix_target == "R1.flow_rate" and a.params.fix_value == 3
        for a in oc.actions
    )
    assert result.issues == build_advice(report, view, doc, recovery, "full").issues
    recovery.state_seq += 1
    assert (
        build_advice(report, view, doc, recovery, "quick").latest_recovery_job is None
    )


@pytest.mark.unit
@pytest.mark.parametrize("dof,kind", [(-1, "dof_over"), (1, "dof_under")])
def test_dof(dof, kind):
    projection = ModelProjection(
        rev=0,
        state_seq=0,
        dof=dof,
        struct_hash="",
        variables=[dict(name="fs.x", fixed=False, value=4)],
    )
    doc = FlowsheetDocument(specs=[dict(target="y", value=1)])
    issue = build_advice(
        DiagnosticsReport(dof=dof), projection, doc, None, "quick"
    ).issues[0]
    assert issue.kind == kind and issue.severity == "critical"
    params = issue.actions[0].params
    assert (params.unfix_target, params.fix_target) == (
        ("y", None) if dof < 0 else (None, "x")
    )
