"""Exercise authenticated transport and the real isolated solver jobs."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from idaes_studio.contracts.kernel_msgs import JobProgress
from idaes_studio.distillation.facade import DistillationFacade
from idaes_studio.distillation.contracts import FugEstimate
from idaes_studio.distillation.fug import estimate
from idaes_studio.kernel.builder import build_model
from idaes_studio.server.supervisor import StudioError
from idaes_studio.tests.mcp.test_mcp_and_chat import _live, _client
from idaes_studio.workspace import save_flowsheet_atomic

from .conftest import document


@pytest.mark.integration
@pytest.mark.solver
def test_authenticated_workflow(studio_project_dir, inputs):
    save_flowsheet_atomic(studio_project_dir, document())
    body = inputs.model_dump()
    base = "/api/distillation"

    async def exercise():
        async with (
            _live(studio_project_dir) as (app, http),
            _client(app.state.server_info["mcp_url"], studio_project_dir) as client,
        ):
            s = app.state.service
            assert (
                await http.get(
                    base + "/columns", headers={"Authorization": "Bearer invalid"}
                )
            ).status_code == 401
            assert (await http.get(base + "/columns")).json()["columns"][0][
                "components"
            ] == ["benzene", "toluene"]
            assert (await http.get(base + "/thermo/profile")).status_code == 404
            assert (await http.get(base + "/col/profile")).json()[
                "status"
            ] == "unsolved"
            for args, code in [
                (dict(expected_rev=1), 409),
                (dict(expected_state_seq=1), 409),
                (dict(light_key="bad"), 422),
                (dict(extra=True), 422),
            ]:
                assert (
                    await http.post(base + "/col/fug", json={**body, **args})
                ).status_code == code
            s.active_job = JobProgress(job_id="other", stage="Starting")
            try:
                assert (
                    await http.post(base + "/col/warm-start", json=body)
                ).status_code == 409
            finally:
                s.active_job = None
            fug = (
                (await http.post(base + "/col/fug", json=body))
                .raise_for_status()
                .json()
            )
            tool = await client.call_tool(
                "distillation", {"unit_id": "col", "action": "fug", "inputs": body}
            )
            assert tool.structured_content == fug
            assert s.state_seq == 0
            response = (
                (await http.post(base + "/col/warm-start", json=body, timeout=180))
                .raise_for_status()
                .json()
            )
            assert response["status"] == "converged", response["message"]
            assert response["estimate"] == fug
            assert response["solve_job_id"] == s.latest_run.job_id
            assert response["initialization_job_id"] != response["solve_job_id"]
            assert "initialize" not in s.latest_run.stages
            profile = (await http.get(base + "/col/profile")).json()
            assert (
                profile["state_seq"] == 2 and profile["summary"]["balances"]["passed"]
            )
            assert (
                profile
                == response["profile"]
                == (
                    await client.call_tool("distillation", {"unit_id": "col"})
                ).structured_content
            )
            assert (
                await http.post(base + "/col/warm-start", json=body)
            ).status_code == 409
            # A real iteration limit retains the available iterate and closure.
            failed = await s.solve_flowsheet(
                pipeline="direct", options={"max_iter": 0}, wait=True
            )
            assert failed.status == "failed"
            retained = (await http.get(base + "/col/profile")).json()
            assert retained["status"] == "failed" and len(retained["stages"]) == 12
            assert not retained["summary"]["balances"]["passed"]

    asyncio.run(exercise())


@pytest.mark.component
@pytest.mark.solver
def test_intervening_edit_and_cancel(tmp_path, inputs):
    est = FugEstimate.model_validate(
        estimate(build_model(document(), tmp_path).fs.col, inputs)
    )

    async def exercise():
        s = SimpleNamespace(
            rev=0,
            state_seq=0,
            _writer=asyncio.Lock(),
            active_job=None,
            solve_flowsheet=AsyncMock(),
        )
        facade = DistillationFacade(s)
        facade.fug = AsyncMock(return_value=est)

        async def initialize(**kwargs):
            s.state_seq += 2
            return SimpleNamespace(job_id="init", status="converged", error=None)

        s.initialize_flowsheet = initialize
        with pytest.raises(StudioError, match="changed"):
            await facade.warm_start("col", inputs)
        s.state_seq = 0
        s.initialize_flowsheet = AsyncMock(
            return_value=SimpleNamespace(job_id="init", status="cancelled", error=None)
        )
        result = await facade.warm_start("col", inputs)
        assert result.status == "cancelled" and result.solve_job_id is None
        s.solve_flowsheet.assert_not_awaited()

    asyncio.run(exercise())


@pytest.mark.component
@pytest.mark.solver
def test_unpublished_solve(tmp_path, inputs):
    est = FugEstimate.model_validate(
        estimate(build_model(document(), tmp_path).fs.col, inputs)
    )
    s = SimpleNamespace(rev=0, state_seq=0, _writer=asyncio.Lock(), active_job=None)
    facade = DistillationFacade(s)
    facade.fug = AsyncMock(return_value=est)

    async def initialize(**kwargs):
        s.state_seq += 1
        return SimpleNamespace(job_id="init", status="converged", error=None)

    s.initialize_flowsheet = initialize
    for status in ("failed", "infeasible", "timeout"):
        s.state_seq = 0
        s.solve_flowsheet = AsyncMock(
            return_value=SimpleNamespace(
                job_id="solve",
                status=status,
                error=SimpleNamespace(message="No publication"),
            )
        )
        result = asyncio.run(facade.warm_start("col", inputs))
        assert result.status == status and result.message == "No publication"
        assert result.estimate == est and result.profile is None
        assert (result.initialization_job_id, result.solve_job_id) == ("init", "solve")

    async def conflicting_solve(**kwargs):
        s.rev += 1
        return SimpleNamespace(job_id="solve", status="failed", error=None)

    s.state_seq = 0
    s.solve_flowsheet = conflicting_solve
    with pytest.raises(StudioError, match="changed"):
        asyncio.run(facade.warm_start("col", inputs))
