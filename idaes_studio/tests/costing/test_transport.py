import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from idaes_studio.server import create_app, get_token
from idaes_studio.workspace import init_project, load_flowsheet

pytestmark = pytest.mark.integration


@pytest.fixture
def custom(studio_project_dir, spec):
    root = studio_project_dir
    init_project(root)
    (root / "hooks.py").write_text("""
from idaes.core import UnitModelBlock
import pyomo.environ as pyo
def post_build(m):
    m.fs.U = b = UnitModelBlock()
    b.flow = pyo.Var(initialize=1,units=pyo.units.mol/pyo.units.s)
    b.power = pyo.Param(initialize=-1000,units=pyo.units.W,mutable=True)
    b.balance = pyo.Constraint(expr=b.flow == 2*pyo.units.mol/pyo.units.s)
def custom_init(m):
    pass
""")
    (root / "custom" / "costing.py").write_text("""
from idaes.models.costing.SSLW import SSLWCosting as Costing
import pyomo.environ as pyo
def capital(block):
    block.capital_cost = pyo.Var(initialize=1,bounds=(0,None),units=pyo.units.USD_CE500)
    block.capital_cost_constraint = pyo.Constraint(expr=block.capital_cost==500*pyo.units.USD_CE500)
METHODS={"purchase":capital}
""")
    spec.update(
        package="custom",
        units={"U": dict(method="purchase", provenance="illustrative")},
    )
    spec["product"]["target"] = "U.flow"
    spec["utilities"].pop("heat")
    spec["utilities"]["power"]["terms"] = [dict(target="U.power", sign=-1)]
    return root, spec


def test_auth_draft_save_undo_rollback(custom, monkeypatch):
    root, spec = custom
    app = create_app(root, enable_watcher=False, allow_testserver=True, mount_mcp=False)
    path = root / "flowsheet.yaml"
    original = path.read_text()
    with TestClient(app) as api:
        url = "/api/costing/"
        assert api.get(url + "packages").status_code == 401
        api.headers["Authorization"] = "Bearer " + get_token(root)
        s = app.state.service
        body = dict(expected_rev=s.rev, costing=spec)
        assert (
            api.post(url + "evaluate", json={"expected_rev": s.rev + 1}).status_code
            == 409
        )
        with monkeypatch.context() as patch:
            patch.setattr(s, "active_job", SimpleNamespace(job_id="running"))
            assert api.post(url + "save", json=body).status_code == 409
        response = api.post(url + "evaluate", json={"unexpected": 2})
        assert response.status_code == 422 and set(response.json()["error"]) == {
            "field",
            "message",
            "code",
        }
        caps = api.get(url + "packages")
        assert caps.status_code == 200, caps.text
        assert caps.json()["costing"] is None
        assert next(p for p in caps.json()["packages"] if p["id"] == "custom")[
            "available"
        ]
        response = api.post(url + "evaluate", json=body)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["status"] == "ok", result
        import json

        assert '"source": null' not in json.dumps(result["costing"])
        assert "capacity_factor" not in result["costing"]["finance"]
        assert result["kpis"]["total_capex"]["reason"] is None
        assert result["equipment"][0]["native"]["value"] == pytest.approx(603.1)
        assert result["expenses"][0]["annual_cost"]["value"] == pytest.approx(640)
        assert result["production"]["value"] == pytest.approx(2 * 3600 * 8000)
        assert (
            path.read_text() == original
            and s.document.costing is None
            and s.rev == body["expected_rev"]
        )
        response = api.post(url + "save", json=body)
        assert response.status_code == 200, response.text
        assert (
            load_flowsheet(root).costing == s.document.costing
            and s.document.costing.package == "custom"
        )
        saved_request = dict(expected_rev=s.rev, metric="annual_opex")
        driver = dict(kind="assumption", path="utilities.power.rate")
        sweep = api.post(
            url + "sensitivity",
            json=dict(**saved_request, driver=driver, values=[0.08, 0.1]),
        )
        assert sweep.status_code == 200, sweep.text
        points = sweep.json()["points"]
        assert points[1]["result"]["value"] - points[0]["result"][
            "value"
        ] == pytest.approx(160)
        for method, parameters in [
            ("tornado", dict(factors=[dict(driver=driver, low=0.07, high=0.09)])),
            (
                "monte-carlo",
                dict(
                    samples=5,
                    bins=2,
                    seed=42,
                    inputs=[
                        dict(
                            driver=driver,
                            distribution=dict(kind="uniform", low=0.07, high=0.09),
                        )
                    ],
                ),
            ),
        ]:
            report = api.post(url + method, json={**saved_request, **parameters})
            assert report.status_code == 200, report.text
            assert report.json()["counts"]["ok"] == parameters.get("samples", 2)
        assert api.post("/api/undo").is_success and load_flowsheet(root).costing is None
        assert (
            api.post("/api/redo").is_success
            and load_flowsheet(root).costing.package == "custom"
        )
        delete = dict(expected_rev=s.rev, costing=None)
        saved = path.read_text()
        with monkeypatch.context() as patch:
            patch.setattr(
                s, "_reload", AsyncMock(side_effect=RuntimeError("reload failed"))
            )
            assert api.post(url + "save", json=delete).status_code == 500
            assert path.read_text() == saved
        path.write_text(
            saved.replace("version: 1", "version: 1\ndescription: external", 1).replace(
                "description: ''", ""
            )
        )
        assert api.post(url + "save", json=delete).status_code == 409
        path.write_text(saved)
        assert api.post(url + "save", json=delete).is_success
        assert s.document.costing is None


def test_direct_mcp(custom):
    fastmcp = pytest.importorskip("fastmcp")
    from idaes_studio.mcp.server import create_mcp
    from idaes_studio.costing.contracts import OPERATIONS
    from idaes_studio.server import StudioService

    root, spec = custom

    async def exercise():
        service = StudioService(root, enable_watcher=False)
        await service.start()
        try:
            async with fastmcp.Client(create_mcp(service)) as client:
                tools = {
                    t.name: t.input_schema
                    for t in await client.list_tools()
                    if t.name.startswith("costing_")
                }
                assert set(tools) == {
                    "costing_packages",
                    "costing_evaluate",
                    "costing_sensitivity",
                    "costing_tornado",
                    "costing_monte_carlo",
                }
                for name, schema in tools.items():
                    expected = OPERATIONS[name[8:]][0].model_json_schema()
                    assert schema["properties"].keys() == expected["properties"].keys()
                    assert set(schema.get("required", [])) == set(
                        expected.get("required", [])
                    )
                body = dict(expected_rev=service.rev, costing=spec)
                result = await client.call_tool("costing_evaluate", body)
                assert result.structured_content["kpis"]["total_capex"][
                    "value"
                ] == pytest.approx(816 * 3)
                invalid = deepcopy(body)
                invalid["costing"]["units"]["U"]["method"] = "missing"
                error = (
                    await client.call_tool("costing_evaluate", invalid)
                ).structured_content["error"]
                assert (
                    error["code"] == "VALIDATION_ERROR"
                    and "missing" in error["message"]
                )
        finally:
            await service.close()

    asyncio.run(exercise())
