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
"""Recovery dispatch, persisted undo and kernel diagnostics."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

pytest.importorskip("fastapi")

from idaes_studio.contracts.mcp_io import SolveFlowsheetOutput
from idaes_studio.recovery.contracts import RemediateInput
from idaes_studio.recovery.facade import RecoveryFacade
from idaes_studio.server import StudioService
from idaes_studio.server.supervisor import StudioError
from idaes_studio.workspace import init_project


@pytest.mark.integration
def test_advice_includes_published_failed_job(studio_project_dir):
    init_project(studio_project_dir)
    (studio_project_dir / "hooks.py").write_text("""import pyomo.environ as pyo
def post_build(m):
    m.fs.x = pyo.Var(initialize=1, bounds=(0, 2))
def custom_constraints(m):
    m.fs.balance = pyo.Constraint(expr=m.fs.x == 3)
""")

    async def exercise():
        service = StudioService(studio_project_dir, enable_watcher=False)
        await service.start()
        try:
            job = await service.solve_flowsheet(
                pipeline="guided", options={"studio_recovery": {"stages": ["solve"]}}
            )
            assert job.status in ("failed", "infeasible")
            advice = await RecoveryFacade(service).advise()
            assert advice.latest_recovery_job == job.job_id
            failure = next(i for i in advice.issues if i.kind == "solver_failure")
            assert any(a.kind == "rescale_flowsheet" for a in failure.actions)
        finally:
            await service.close()

    asyncio.run(exercise())


@pytest.mark.component
def test_patch_and_undo(studio_project_dir):
    init_project(studio_project_dir)
    (studio_project_dir / "hooks.py").write_text("""import pyomo.environ as pyo
def post_build(m):
    m.fs.x = pyo.Var(initialize=4, bounds=(4,8))
def custom_constraints(m):
    m.fs.balance = pyo.Constraint(expr=m.fs.x == 5)
""")

    async def exercise():
        service = StudioService(studio_project_dir, enable_watcher=False)
        await service.start()
        try:
            facade = RecoveryFacade(service)
            before = service.document

            async def apply():
                advice = await facade.advise()
                action = next(i for i in advice.issues if i.kind == "at_bound").actions[
                    0
                ]
                request = RemediateInput(
                    action=action,
                    expected_rev=advice.rev,
                    expected_state_seq=advice.state_seq,
                    then_solve=False,
                )
                result = await facade.remediate(request)
                assert (
                    result.patch.ok
                    and (
                        studio_project_dir
                        / "snapshots"
                        / f"{result.checkpoint}.json.gz"
                    ).exists()
                )
                with pytest.raises(StudioError) as err:
                    await facade.remediate(request)
                assert err.value.code == "REV_CONFLICT"
                return result.remediation_id

            key = await apply()
            v = (await service.get_projection()).variables[0]
            assert (v.lb, v.ub) == (3, 8)
            assert (await facade.rollback(key)).method == "undo"
            assert service.document == before
            v = (await service.get_projection()).variables[0]
            assert (v.lb, v.value) == (4, 4)
            assert (await facade.rollback(key)).status == "rejected"
            key = await apply()
            await service.apply_flowsheet_patch(
                expected_rev=service.rev, ops=[dict(op="set_spec", target="x", value=6)]
            )
            result = await facade.rollback(key)
            assert result.method == "snapshot" and result.status in (
                "rolled_back",
                "rejected",
            )
            assert service.document.specs[-1].value == 6
        finally:
            await service.close()

    asyncio.run(exercise())


@pytest.mark.unit
@pytest.mark.parametrize(
    "kind,stages,units",
    [
        ("reinitialize_unit", ["unit_initialize", "solve"], ["H"]),
        ("rescale_unit", ["scale", "solve"], ["H"]),
        ("rescale_flowsheet", ["scale", "solve"], []),
    ],
)
def test_job_rollback(tmp_path, kind, stages, units):
    service = SimpleNamespace(
        project_dir=tmp_path,
        rev=1,
        state_seq=2,
        active_job=None,
        snapshot_manage=AsyncMock(),
        get_status=AsyncMock(return_value=dict(undo_depth=0, struct_hash="h")),
        solve_flowsheet=AsyncMock(
            return_value=SolveFlowsheetOutput(job_id="j", status="running")
        ),
    )
    facade = RecoveryFacade(service)
    params = {"kind": kind}
    if units:
        params["unit_id"] = "H"
    request = RemediateInput(
        expected_rev=1,
        expected_state_seq=2,
        action=dict(
            action_id="a",
            kind=kind,
            title="",
            description="",
            params=params,
            risk="safe",
            requires_confirmation=False,
            rollback="snapshot",
        ),
    )

    async def exercise():
        service.active_job = True
        with pytest.raises(StudioError) as err:
            await facade.remediate(request)
        assert err.value.code == "JOB_RUNNING"
        service.active_job = None
        result = await facade.remediate(request, actor="test")
        job = service.solve_flowsheet.await_args.args[0]
        assert job.pipeline == "guided"
        plan = job.options["studio_recovery"]
        assert (plan["stages"], plan["units"], plan["remediation_id"]) == (
            stages,
            units,
            result.remediation_id,
        )
        record = json.loads(next(tmp_path.rglob("*.json")).read_text())
        assert record["job_id"] == "j" and record["checkpoint"] == result.checkpoint
        service.snapshot_manage.side_effect = ValueError("Structure mismatch")
        assert (await facade.rollback(result.remediation_id)).status == "rejected"
        service.snapshot_manage.side_effect = None
        assert (await facade.rollback(result.remediation_id)).status == "rolled_back"
        service.snapshot_manage.assert_awaited_with(
            action="restore", name=result.checkpoint, actor="human"
        )

    asyncio.run(exercise())


@pytest.mark.unit
def test_scaling(monkeypatch):
    import pyomo.environ as pyo
    from idaes_studio.adapters import diagnostics

    m = pyo.ConcreteModel()
    m.x = pyo.Var(range(55), initialize=1)
    m.eq = pyo.Constraint(range(55), rule=lambda m, i: (i + 1) * 1e5 * m.x[i] == 1)
    result = diagnostics.run_diagnostics(m, checks=["scaling"])
    assert result.scaling, result.warnings
    for items in (
        result.scaling.badly_scaled_variables,
        result.scaling.badly_scaled_constraints,
        result.scaling.large_residuals,
    ):
        assert len(items) == 50
        assert items[0].name.endswith("[54]") and items[-1].name.endswith("[5]")
    assert result.scaling.large_residuals[0].value == 55e5 - 1

    def unavailable(*args, **kwargs):
        raise RuntimeError("No Jacobian")

    monkeypatch.setattr(diagnostics, "extreme_jacobian_rows", unavailable)
    result = diagnostics.run_diagnostics(m, checks=["scaling"])
    assert result.scaling is None and result.warnings[0].code == "scaling_failed"
