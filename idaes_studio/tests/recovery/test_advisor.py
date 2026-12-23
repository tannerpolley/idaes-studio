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
from idaes_studio.recovery.mapping import unit_label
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


@pytest.mark.unit
def test_fixed_out_of_bounds_issues_and_boundaries():
    units = {"Feed": dict(type_id="models:Feed"), "H101": dict(type_id="models:Heater")}
    doc = FlowsheetDocument(units=units)
    variables = [
        # Above upper limit with derived Pa units.
        dict(
            name="fs.Feed.properties[0.0].pressure",
            fixed=True,
            value=2e6,
            lb=1e5,
            ub=1e6,
            units="kg/m/s**2",
        ),
        # Below lower limit (positive) with derived J/mol units.
        dict(
            name="fs.H101.control_volume.properties_out[0.0].enth_mol",
            fixed=True,
            value=-500,
            lb=100,
            ub=5000,
            units="kg*m**2/mol/s**2",
        ),
        # Below zero lower limit: critical issue, but no flip_spec to 0 offered.
        dict(
            name="fs.Feed.flow_mol[0.0]",
            fixed=True,
            value=-10,
            lb=0,
            ub=None,
            units="mol/s",
        ),
        # Inverted bounds (lb > ub): critical issue, no flip_spec offered.
        dict(
            name="fs.H101.custom_ratio[0.0]",
            fixed=True,
            value=5,
            lb=10,
            ub=2,
            units="dimensionless",
        ),
        # Fixed OOB variable absent from report.warnings (e.g. deactivated block):
        # must not be flagged by build_advice.
        dict(
            name="fs.H101.inactive_pressure[0.0]",
            fixed=True,
            value=9e6,
            lb=1e5,
            ub=1e6,
            units="kg/m/s**2",
        ),
        # Valid fixed active bound (value == ub): must emit zero issues.
        dict(
            name="fs.H101.heat_duty[0.0]",
            fixed=True,
            value=500,
            lb=-500,
            ub=500,
            active_bound="ub",
            units="kg*m**2/s**3",
        ),
        # Free variable at bound: stays at_bound, not fixed_out_of_bounds.
        dict(
            name="fs.H101.outlet_temp[0.0]",
            fixed=False,
            value=800,
            lb=200,
            ub=800,
            active_bound="ub",
            units="K",
        ),
    ]
    view = ModelProjection(
        rev=1,
        state_seq=2,
        struct_hash="h",
        dof=0,
        variables=variables,
        topology=dict(units=units, arcs={}),
    )
    report = DiagnosticsReport(
        dof=0,
        warnings=[
            dict(
                code="numerical_failed",
                message="InfeasibleConstraintException: trivially infeasible",
            ),
            dict(
                code="fixed_out_of_bounds",
                components=["fs.Feed.properties[0.0].pressure"],
                message="fs.Feed.properties[0.0].pressure is fixed at 2000000 Pa, above its upper limit of 1000000 Pa.",
            ),
            # Duplicate component must be deduplicated cleanly.
            dict(
                code="fixed_out_of_bounds",
                components=["fs.Feed.properties[0.0].pressure"],
                message="duplicate",
            ),
            dict(
                code="fixed_out_of_bounds",
                components=["fs.H101.control_volume.properties_out[0.0].enth_mol"],
                message="fs.H101.control_volume.properties_out[0.0].enth_mol is fixed at -500 J/mol, below its lower limit of 100 J/mol.",
            ),
            dict(
                code="fixed_out_of_bounds",
                components=["fs.Feed.flow_mol[0.0]"],
                message="fs.Feed.flow_mol[0.0] is fixed at -10 mol/s, below its lower limit of 0 mol/s.",
            ),
            dict(
                code="fixed_out_of_bounds",
                components=["fs.H101.custom_ratio[0.0]"],
                message="fs.H101.custom_ratio[0.0] is fixed at 5, below its lower limit of 10.",
            ),
        ],
    )
    advice = build_advice(report, view, doc, None, "quick")

    assert advice.checks_failed == ["Numerical checks"]
    oob = [i for i in advice.issues if i.kind == "fixed_out_of_bounds"]
    assert len(oob) == 4
    assert all(i.severity == "critical" for i in oob)

    # Plain-language check: no fs. or _ or raw kg/m/s**2 in visible strings.
    visible = [advice.summary, *advice.checks_run, *advice.checks_failed]
    for issue in advice.issues:
        visible.extend(
            [
                issue.title,
                issue.explanation,
                *(a.title for a in issue.actions),
                *(a.description for a in issue.actions),
            ]
        )
    joined = " ".join(visible)
    assert not re.search(r"fs\.|_", joined), joined
    assert "kg/m/s**2" not in joined and "kg*m**2/mol/s**2" not in joined

    by_var = {i.refs[0].name: i for i in oob}

    p = by_var["fs.Feed.properties[0.0].pressure"]
    assert p.unit_id == "Feed"
    assert p.equipment_label == "Feed"
    assert p.title == "Pressure fixed above upper limit"
    assert "2000000 Pa" in p.explanation and "1000000 Pa" in p.explanation
    assert [(e.label, e.display, e.threshold) for e in p.evidence] == [
        ("Fixed value", "2000000 Pa", "Upper limit 1000000 Pa"),
        ("Valid range", "100000 Pa to 1000000 Pa", None),
    ]
    assert len(p.actions) == 1
    pa = p.actions[0]
    assert pa.kind == "flip_spec"
    assert pa.title == "Set to upper limit"
    assert pa.risk == "changes_specs" and pa.requires_confirmation and pa.rollback == "undo"
    assert pa.params.unfix_target is None
    assert pa.params.fix_target == "Feed.properties[0.0].pressure"
    assert pa.params.fix_value == 1e6 and pa.params.units is None

    h = by_var["fs.H101.control_volume.properties_out[0.0].enth_mol"]
    assert h.unit_id == "H101"
    assert h.equipment_label == "Heater H101"
    assert h.title == "Molar enthalpy fixed below lower limit"
    assert "-500 J/mol" in h.explanation and "100 J/mol" in h.explanation
    assert len(h.actions) == 1 and h.actions[0].title == "Set to lower limit"
    assert h.actions[0].params.fix_value == 100

    f = by_var["fs.Feed.flow_mol[0.0]"]
    assert f.title == "Molar flow fixed below lower limit"
    assert len(f.evidence) == 1
    assert f.actions == []

    inv = by_var["fs.H101.custom_ratio[0.0]"]
    assert inv.title == "Custom ratio fixed below lower limit"
    assert len(inv.evidence) == 1
    assert inv.actions == []

    # Valid fixed active bound and unwarned (inactive) variable produced no issue;
    # free active bound stayed at_bound.
    assert "fs.H101.heat_duty[0.0]" not in by_var
    assert "fs.H101.inactive_pressure[0.0]" not in by_var
    at_bound = [i for i in advice.issues if i.kind == "at_bound"]
    assert len(at_bound) == 1
    assert [r.name for r in at_bound[0].refs] == ["fs.H101.outlet_temp[0.0]"]
    assert all(a.kind != "relax_bound" for i in oob for a in i.actions)


@pytest.mark.unit
def test_unit_label_avoids_duplicate_names():
    assert unit_label("Feed", "models:Feed") == "Feed"
    assert unit_label("heater", "models:Heater") == "Heater"
    assert unit_label("H101", "models:Heater") == "Heater H101"
    assert unit_label("R1", "models:StoichiometricReactor") == "Stoichiometric Reactor R1"
    assert unit_label(None, None) == "Flowsheet"


@pytest.mark.component
def test_deactivated_block_fixed_variable_not_flagged(studio_project_dir):
    import asyncio
    import pyomo.environ as pyo

    pytest.importorskip("fastapi")
    from idaes_studio.adapters.diagnostics import run_diagnostics
    from idaes_studio.limits import FIXED_OUT_OF_BOUNDS_CODE
    from idaes_studio.recovery.facade import RecoveryFacade
    from idaes_studio.server import StudioService
    from idaes_studio.workspace import init_project, save_flowsheet_atomic

    # Direct diagnostics check on an in-memory model with a deactivated sub-block.
    m = pyo.ConcreteModel()
    m.fs = pyo.Block()
    m.fs.sub = pyo.Block()
    m.fs.sub.p = pyo.Var(initialize=150, bounds=(29, 100), units=pyo.units.kPa)
    m.fs.sub.p.fix()
    m.fs.sub.deactivate()
    m.fs.ok = pyo.Var(initialize=50, bounds=(29, 100), units=pyo.units.kPa)
    m.fs.ok.fix()
    direct = run_diagnostics(m, checks=["dm"])
    assert [w for w in direct.warnings if w.code == FIXED_OUT_OF_BOUNDS_CODE] == []

    # End-to-end check through StudioService + RecoveryFacade where projection.variables
    # still lists variables from the deactivated sub-block.
    init_project(studio_project_dir)
    (studio_project_dir / "hooks.py").write_text(
        "import pyomo.environ as pyo\n"
        "def post_build(m):\n"
        "    m.fs.sub = pyo.Block()\n"
        "    m.fs.sub.p_inactive = pyo.Var(initialize=150, bounds=(29, 100), units=pyo.units.kPa)\n"
        "    m.fs.sub.p_inactive.fix()\n"
        "    m.fs.sub.deactivate()\n"
        "    m.fs.p_active = pyo.Var(initialize=50, bounds=(29, 100), units=pyo.units.kPa)\n"
        "    m.fs.y = pyo.Var(initialize=50, units=pyo.units.kPa)\n"
        "def custom_constraints(m):\n"
        "    m.fs.balance = pyo.Constraint(expr=m.fs.y == m.fs.p_active)\n"
    )
    save_flowsheet_atomic(
        studio_project_dir,
        FlowsheetDocument(specs=[dict(target="p_active", value=50)]),
    )

    async def exercise():
        service = StudioService(studio_project_dir, enable_watcher=False)
        await service.start()
        try:
            proj = await service.get_projection()
            # Confirm the inactive variable really is present in projection.variables.
            assert any(v.name == "fs.sub.p_inactive" for v in proj.variables)
            assert [
                w for w in proj.diagnostics.warnings if w.code == FIXED_OUT_OF_BOUNDS_CODE
            ] == []

            facade = RecoveryFacade(service)
            advice = await facade.advise()
            assert [i for i in advice.issues if i.kind == "fixed_out_of_bounds"] == []
        finally:
            await service.close()

    asyncio.run(exercise())


@pytest.mark.component
def test_remediate_fixed_out_of_bounds_and_undo(studio_project_dir):
    import asyncio

    pytest.importorskip("fastapi")
    from idaes_studio.recovery.contracts import RemediateInput
    from idaes_studio.recovery.facade import RecoveryFacade
    from idaes_studio.server import StudioService
    from idaes_studio.workspace import init_project, save_flowsheet_atomic

    init_project(studio_project_dir)
    (studio_project_dir / "hooks.py").write_text(
        "import pyomo.environ as pyo\n"
        "def post_build(m):\n"
        "    m.fs.pressure = pyo.Var(initialize=50, bounds=(29, 100), units=pyo.units.kPa)\n"
        "    m.fs.y = pyo.Var(initialize=50, units=pyo.units.kPa)\n"
        "def custom_constraints(m):\n"
        "    m.fs.balance = pyo.Constraint(expr=m.fs.y == m.fs.pressure)\n"
    )
    save_flowsheet_atomic(
        studio_project_dir,
        FlowsheetDocument(specs=[dict(target="pressure", value=150)]),
    )

    async def exercise():
        service = StudioService(studio_project_dir, enable_watcher=False)
        await service.start()
        try:
            facade = RecoveryFacade(service)
            advice = await facade.advise()
            oob = [i for i in advice.issues if i.kind == "fixed_out_of_bounds"]
            assert len(oob) == 1
            action = oob[0].actions[0]
            assert action.title == "Set to upper limit"
            result = await facade.remediate(
                RemediateInput(
                    action=action,
                    expected_rev=advice.rev,
                    expected_state_seq=advice.state_seq,
                    then_solve=False,
                )
            )
            assert result.status == "applied" and result.patch.ok
            assert result.patch.warnings == []

            cleared = await facade.advise()
            assert [i for i in cleared.issues if i.kind == "fixed_out_of_bounds"] == []

            rolled = await facade.rollback(result.remediation_id)
            assert rolled.status == "rolled_back" and rolled.method == "undo"

            restored = await facade.advise()
            assert len(
                [i for i in restored.issues if i.kind == "fixed_out_of_bounds"]
            ) == 1
        finally:
            await service.close()

    asyncio.run(exercise())
