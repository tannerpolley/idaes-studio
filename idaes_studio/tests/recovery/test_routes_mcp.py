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
"""Integration through the guarded app and FastMCP."""

from unittest.mock import AsyncMock

import pytest

pytest.importorskip("fastmcp")
from fastapi.testclient import TestClient
from fastmcp import Client

from idaes_studio.contracts.mcp_io import SolveFlowsheetOutput
from idaes_studio.recovery import contracts as c
from idaes_studio.server import create_app, get_token
from idaes_studio.workspace import init_project


@pytest.mark.component
def test_routes_and_mcp(studio_project_dir, monkeypatch):
    project = studio_project_dir
    init_project(project)
    (project / "hooks.py").write_text("""import pyomo.environ as pyo
def post_build(m):
    m.fs.x = pyo.Var(initialize=3,bounds=(3,7))
def custom_constraints(m):
    m.fs.balance = pyo.Constraint(expr=m.fs.x == 4)
""")
    app = create_app(project, port=8910, enable_watcher=False)
    solve = AsyncMock(return_value=SolveFlowsheetOutput(job_id="j", status="running"))
    monkeypatch.setattr(app.state.service, "solve_flowsheet", solve)
    for key, day in (("j", 2), ("old", 1)):
        path = project / ".idaes-studio" / "jobs" / key / "recovery"
        path.mkdir(parents=True)
        report = c.RecoveryReport(
            job_id=key,
            plan={},
            status="failed",
            rev=0,
            state_seq=0,
            struct_hash="h",
            started_at=f"2026-01-0{day}T00:00:00Z",
            stages=[dict(id="solve", status="failed", summary="Failed")],
            evidence=dict(
                job_dir=key, pre_snapshot="before", ipopt_log="log", trace="trace"
            ),
            message="Failed",
        )
        (path / "report.json").write_text(report.model_dump_json())
    url = "/api/recovery/"
    with TestClient(app, base_url="http://127.0.0.1:8910") as client:
        assert client.get(url + "jobs").status_code == 401
        client.headers["Authorization"] = "Bearer " + get_token(project)
        assert client.get(url + "jobs/missing").status_code == 404
        assert client.get(url + "jobs/invalid%5Cname").status_code == 422
        jobs = client.get(url + "jobs?limit=1").json()
        assert len(jobs) == 1
        latest = c.RecoveryJobSummary.model_validate(jobs[0])
        assert (latest.job_id, latest.failed_stage) == ("j", "solve")
        assert (
            c.RecoveryReport.model_validate(client.get(url + "jobs/j").json()).job_id
            == "j"
        )
        run = c.RecoveryRunOutput.model_validate(
            client.post(url + "run", json={}).json()
        )
        assert run.job_id == "j" and not solve.await_args.args[0].wait
        advice = c.AdvisorReport.model_validate(
            client.post(url + "advise", json={}).json()
        )
        assert advice.latest_recovery_job == "j"
        action = next(i for i in advice.issues if i.kind == "at_bound").actions[0]
        body = dict(
            action=action.model_dump(),
            expected_rev=advice.rev,
            expected_state_seq=advice.state_seq,
            then_solve=False,
        )
        applied = c.RemediationResult.model_validate(
            client.post(url + "remediate", json=body).json()
        )
        assert applied.status == "applied"
        assert client.post(url + "remediate", json=body).status_code == 409
        rollback = client.post(
            url + "rollback", json={"remediation_id": applied.remediation_id}
        )
        assert c.RollbackResult.model_validate(rollback.json()).status == "rolled_back"

        async def check_tools():
            async with Client(app.state.mcp) as mcp:
                tools = {t.name: t for t in await mcp.list_tools()}
                assert {
                    "recovery_run",
                    "recovery_report",
                    "convergence_advice",
                    "apply_remediation",
                    "rollback_remediation",
                } <= tools.keys()
                assert (
                    tools["recovery_run"].input_schema["properties"]["wait"]["default"]
                    is True
                )
                result = await mcp.call_tool("convergence_advice", {})
                assert (
                    len(
                        c.AdvisorReport.model_validate(
                            result.structured_content
                        ).checks_run
                    )
                    == 3
                )
                result = await mcp.call_tool("recovery_run", {})
                assert result.structured_content["report"]["job_id"] == "j"
                assert solve.await_args.kwargs["actor"].startswith("MCP:")
                result = await mcp.call_tool("recovery_report", {"job_id": "../bad"})
                assert result.structured_content["error"]["code"] == "VALIDATION_ERROR"

        client.portal.call(check_tools)
