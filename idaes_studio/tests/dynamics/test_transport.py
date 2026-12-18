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
"""Detached simulation through authenticated HTTP and mounted MCP."""

import asyncio
from copy import deepcopy
import json
import sys

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("fastmcp")

from idaes_studio.dynamics import facade
from idaes_studio.dynamics.benchmark import benchmark_document, template_yaml
from idaes_studio.tests.mcp.test_mcp_and_chat import _client, _live
from idaes_studio.workspace import init_project, save_flowsheet_atomic

pytestmark = pytest.mark.integration
BASE = "/api/dynamics/"


async def post(api, path, **body):
    response = await api.post(BASE + path, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def problem(response, status=422, code="VALIDATION_ERROR"):
    assert response.status_code == status, response.text
    error = response.json()["error"]
    assert set(error) == {"code", "message", "details"}
    assert error["code"] == code


def test_validation(studio_project_dir):
    root = studio_project_dir
    init_project(root)

    async def exercise():
        async with _live(root) as (_, api):
            for method, path in (
                ("GET", "config"),
                ("POST", "seed"),
                ("POST", "run"),
                ("POST", "step-test"),
                ("GET", "runs/unknown"),
            ):
                assert (
                    await api.request(
                        method, BASE + path, headers={"Authorization": "Bearer wrong"}
                    )
                ).status_code == 401
            config = (await api.get(BASE + "config")).json()
            assert (
                config["dynamic"] is None and config["template_yaml"] == template_yaml()
            )
            trial = dict(rev=config["rev"], state_seq=config["state_seq"])
            for path in ("seed", "run"):
                problem(await api.post(BASE + path, json=trial))
            for key in trial:
                problem(
                    await api.post(BASE + "run", json={**trial, key: 1}),
                    409,
                    "REV_CONFLICT",
                )
            for run_id in ("unknown", "0" * 32, "a" * 33):
                problem(await api.get(BASE + "runs/" + run_id))
            for path, fields in (
                ("run", {"wait": 1}),
                ("step-test", {}),
                ("seed", {"other": True}),
            ):
                response = await api.post(BASE + path, json={**trial, **fields})
                assert response.status_code == 422 and isinstance(
                    response.json()["detail"], list
                )
            dynamic = benchmark_document().dynamic.model_dump(mode="json")
            dynamic["t_end"] = "overflow"
            body = json.dumps(dict(trial, dynamic=dynamic)).replace(
                '"overflow"', "1e309"
            )
            response = await api.post(
                BASE + "run", content=body, headers={"Content-Type": "application/json"}
            )
            assert response.status_code == 422
            assert isinstance(response.json()["detail"], list)
            source = root / "flowsheet.yaml"
            saved = source.read_bytes()
            source.write_text("units: [")
            problem(await api.post(BASE + "seed", json=trial), 409, "REV_CONFLICT")
            source.write_bytes(saved)
            (root / "hooks.py").write_text("# changed")
            problem(await api.post(BASE + "seed", json=trial), 409, "REV_CONFLICT")

    asyncio.run(exercise())


def test_shared_benchmark(studio_project_dir):
    root = studio_project_dir
    save_flowsheet_atomic(root, benchmark_document())

    async def exercise():
        async with (
            _live(root) as (app, api),
            _client(app.state.server_info["mcp_url"], root) as client,
        ):

            async def call(name, **body):
                return (
                    await client.call_tool("dynamics_" + name, body)
                ).structured_content

            service = app.state.service
            assert (await api.post("/api/solve", json={"pipeline": "direct"})).json()[
                "status"
            ] == "converged"
            assert (
                await api.post(
                    "/api/snapshots", json={"action": "save", "name": "operating"}
                )
            ).status_code == 200

            async def steady():
                return (
                    (root / "snapshots/operating.json.gz").read_bytes(),
                    await service.supervisor.request("export_values"),
                    service.rev,
                    service.state_seq,
                    service.document.model_dump_json(),
                    service.latest_run,
                )

            before = await steady()
            config = (await api.get(BASE + "config")).json()
            assert config == await call("config")
            assert config["units"] == ["tank"]
            trial = dict(rev=config["rev"], state_seq=config["state_seq"])
            named = dict(trial, snapshot="operating")
            for name in ("missing", "../operating"):
                problem(await api.post(BASE + "seed", json=dict(trial, snapshot=name)))
            assert (await call("seed", **trial, extra=True))["error"][
                "code"
            ] == "VALIDATION_ERROR"
            seed = await post(api, "seed", **named)
            assert seed["dof"] == 0 and seed["units_ok"] and len(seed["values"]) == 3
            assert (await call("seed", **trial))["values"] == seed["values"]
            result = await post(api, "run", **named)
            assert result["status"] == "running" and result["checks"] is None
            problem(await api.post(BASE + "run", json=trial), 409, "JOB_RUNNING")
            assert (await call("run", **trial))["error"]["code"] == "JOB_RUNNING"
            run_id = result["run_id"]
            prefix = []
            async with asyncio.timeout(120):
                while result["status"] == "running":
                    await asyncio.sleep(0.1)
                    result = (await api.get(BASE + "runs/" + run_id)).json()
                    assert result["time"][: len(prefix)] == prefix
                    assert all(
                        len(t["values"]) == len(result["time"])
                        for t in result["series"]
                    )
                    if result["status"] == "running":
                        prefix = result["time"]
            assert prefix and len(result["time"]) == 101
            assert result["status"] == "converged", result["error"]
            assert all(
                result["checks"][key]
                for key in (
                    "units_ok",
                    "material_ok",
                    "energy_ok",
                    "residuals_ok",
                    "bounds_ok",
                )
            )
            assert await call("trajectory", run_id=run_id) == result
            assert await steady() == before
            plan = deepcopy(config["dynamic"])
            plan["discretization"]["nfe"] = 10
            other = await call("run", **trial, dynamic=plan)
            assert other["status"] == "converged", other["error"]
            assert (await api.get(BASE + "runs/" + other["run_id"])).json() == other
            step = deepcopy(plan["disturbances"][0])
            step["change"]["value"] = -1
            override = await call("step_test", **named, dynamic=plan, step=step)
            assert override["status"] == "converged", override["error"]
            assert override["dynamic"] == dict(plan, disturbances=[step])
            step["change"]["units"] = "Pa"
            failed = await post(api, "step-test", **named, step=step, wait=True)
            assert failed["status"] == "failed" and failed["error"]
            assert (
                failed["checks"] is None and not failed["time"] and not failed["series"]
            )
            assert failed == await call("trajectory", run_id=failed["run_id"])
            assert await steady() == before
            assert await call("config") == config
            assert (await api.get(BASE + "runs/" + run_id)).json() == result

    asyncio.run(exercise())


def test_worker_crash_deadline_and_shutdown(studio_project_dir, monkeypatch):
    root = studio_project_dir
    save_flowsheet_atomic(root, benchmark_document())
    original = asyncio.create_subprocess_exec
    workers = []
    script = """
import json, sys, time
request = json.load(sys.stdin)
record = {key: request[key] for key in ('rev','state_seq','struct_hash','run_id','snapshot')}
record.update(dynamic=request['document']['dynamic'], status='running', stage='initialize',
              seed=None, time=[0,2], series=[dict(id='x', label='Temperature',unit='tank',
              kind='input',controller_id=None,units='K',values=[303.15,303.15],
              setpoint=None, lower=None, upper=None)], metrics=[], checks=None,
              elapsed_s=0.01,error=None)
print(json.dumps(dict(run=record)),flush=True)
time.sleep(float(sys.argv[1]))
sys.exit(7)
"""

    async def launch(*args, **kwargs):
        assert args == (sys.executable, "-m", "idaes_studio.dynamics.worker")
        process = await original(
            sys.executable, "-c", script, "60" if workers else "0", **kwargs
        )
        workers.append(process)
        return process

    async def exercise():
        async with _live(root) as (app, api):
            monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
            trial = dict(
                rev=app.state.service.rev, state_seq=app.state.service.state_seq
            )
            crashed = await post(api, "run", **trial, wait=True)
            assert (
                crashed["status"] == "failed"
                and crashed["error"]["details"]["exit_code"] == 7
            )
            assert crashed["time"] == [0, 2] and crashed["series"][0]["values"] == [
                303.15,
                303.15,
            ]
            monkeypatch.setattr(facade, "DEADLINE", 1)
            timeout = await post(api, "run", **trial, wait=True)
            assert timeout["status"] == "timeout" and timeout["time"] == crashed["time"]
            assert (await api.get(BASE + "runs/" + crashed["run_id"])).json() == crashed
            records = root / ".idaes-studio/dynamics"
            (records / ("a" * 32)).symlink_to(records / crashed["run_id"])
            problem(await api.get(BASE + "runs/" + "a" * 32))
            monkeypatch.setattr(facade, "DEADLINE", 600)
            running = await post(api, "run", **trial)
            async with asyncio.timeout(5):
                while not (await api.get(BASE + "runs/" + running["run_id"])).json()[
                    "time"
                ]:
                    await asyncio.sleep(0.05)
        assert len(workers) == 3 and all(p.returncode is not None for p in workers)
        stopped = json.loads((records / running["run_id"] / "run.json").read_text())
        assert stopped["status"] == "failed" and stopped["error"]["code"] == "CANCELLED"
        assert stopped["time"] == crashed["time"]

    asyncio.run(exercise())


def test_current_seed_live_edits(studio_project_dir):
    from idaes_studio.server.service import StudioService
    from idaes_studio.server.supervisor import StudioError

    save_flowsheet_atomic(studio_project_dir, benchmark_document())

    async def exercise():
        service = StudioService(
            studio_project_dir, allow_exec=True, enable_watcher=False
        )
        await service.start()
        dynamics = facade.dynamics_for(service)
        try:
            await service.solve_flowsheet(pipeline="direct")
            await service.exec_kernel_python(
                code="fs.tank.outlet.temperature[0].setub(307)", commit_mode="keep"
            )
            with pytest.raises(StudioError, match="bounds.*temperature"):
                await dynamics.seed(
                    facade.c.Trial(rev=service.rev, state_seq=service.state_seq)
                )
            await service.exec_kernel_python(
                code="fs.tank.heat_duty[0].unfix()", commit_mode="keep"
            )
            result = await dynamics.run(
                facade.c.RunInput(
                    rev=service.rev, state_seq=service.state_seq, wait=True
                )
            )
            assert result.status == "failed" and "live DOF 1" in result.error.message
        finally:
            await dynamics.close()
            await service.close()

    asyncio.run(exercise())
