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
"""Drive the HDA demonstration through the public HTTP MCP endpoint."""

import asyncio
import json
from pathlib import Path
import subprocess
import sys
import time

import pytest

pytest.importorskip("fastmcp")
pytest.importorskip("fastapi")
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

REFERENCE = Path(__file__).parents[2] / "examples/hda_membrane/reference_results.json"
FEED = "T_FEED.outlet.flow_mol_comp[0,toluene]"
PRODUCT = "BENZ.inlet.flow_mol_comp[0,benzene]"


BENZENE = "fs.BENZ.properties[0.0].flow_mol_comp[benzene]"
LOSS = "fs.FUEL.properties[0.0].flow_mol_comp[hydrogen]"
TOLUENE = "fs.T_FEED.properties[0.0].flow_mol_comp[toluene]"


def check_values(values, reference):
    # Simulation has no active objective. Evaluate the demo economics independently
    # from the measured MCP variables, in USD/year.
    margin = (
        0.14 * values[BENZENE]
        + 0.004 * values["fs.FUEL.properties[0.0].flow_mol_comp[methane]"]
        + 0.001 * values[LOSS]
        - 0.047 * values[TOLUENE]
        - 0.006 * values["fs.M101.H_FEED_state[0.0].flow_mol_comp[hydrogen]"]
    )
    utilities = (
        0.08
        * sum(
            values[f"fs.{unit}.control_volume.work[0.0]"] for unit in ("C101", "C102")
        )
        + 0.018
        * sum(
            values[f"fs.{unit}.control_volume.heat[0.0]"] for unit in ("H101", "F102")
        )
    ) / 1000
    profit = 8000 * (3600 * margin - utilities) - 3000 * values["fs.MEM101.area"]
    actual = dict(
        benzene_mol_s=values[BENZENE],
        h2_loss_mol_s=values[LOSS],
        benzene_purity=values["fs.BENZ.properties[0.0].mole_frac_comp[benzene]"],
        annual_profit=profit,
    )
    print(actual)
    for key, value in actual.items():
        assert abs(value / reference[key] - 1) < 1e-6, key
    return profit


def check_standalone(path, values):
    # Check the script's public stdout too. The export tool verifies fixed specs.
    script = """import runpy, sys
runpy.run_path(sys.argv[1], run_name="__main__")
assert "idaes.studio" not in sys.modules
"""
    output = subprocess.check_output([sys.executable, "-c", script, path], text=True)
    streams = {
        name: float(value)
        for line in output.splitlines()
        if line.startswith((BENZENE + " ", LOSS + " "))
        for name, value in [line.split()]
    }
    error = max(abs(streams[key] / values[key] - 1) for key in (BENZENE, LOSS))
    print("Standalone stream error", error)
    assert error < 1e-8


@pytest.fixture
def live_project(tmp_path):
    sibling = Path(sys.executable).parent / "idaes-studio"
    cli = str(sibling) if sibling.exists() else "idaes-studio"
    args = ["--project", str(tmp_path)]
    subprocess.run([cli, "init", *args, "--template", "hda_membrane"], check=True)
    runtime = tmp_path / ".idaes-studio"
    discovery = runtime / "server.json"
    with subprocess.Popen([cli, "serve", *args, "--port", "0", "--no-open"]) as server:
        try:
            deadline = time.monotonic() + 90
            while not discovery.exists():
                assert server.poll() is None and time.monotonic() < deadline
                time.sleep(0.1)
            port = json.loads(discovery.read_text())["port"]
            token = (runtime / "token").read_text().strip()
            yield StreamableHttpTransport(
                f"http://127.0.0.1:{port}/mcp",
                headers={"Authorization": f"Bearer {token}"},
            )
        finally:
            server.terminate()
            try:
                server.wait(timeout=15)
            except subprocess.TimeoutExpired:
                server.kill()


@pytest.mark.integration
def test_hda_e2e_mcp(live_project):
    asyncio.run(exercise(live_project))


async def exercise(transport):
    ref = json.loads(REFERENCE.read_text())
    async with Client(transport, timeout=180) as client:

        async def resource(name):
            return json.loads(
                (await client.read_resource("idaes://flowsheet/" + name))[0].text
            )

        async def call(name, /, **args):
            events = []

            async def progress(value, total, message):
                events.append(json.loads(message))

            result = (
                await client.call_tool(name, args, progress_handler=progress)
            ).structured_content
            assert not result.get("error"), result
            if name in ("initialize_flowsheet", "solve_flowsheet"):
                assert result["status"] == "converged", result
                if name == "solve_flowsheet" and args == {"mode": "simulate"}:
                    assert len(events) >= 2 and all(
                        event["job_id"] == result["job_id"] for event in events
                    )
                print(name, len(events), "progress notifications")
            return result

        async def patch(dof, *ops):
            rev = (await resource("status"))["rev"]
            result = await call("apply_flowsheet_patch", expected_rev=rev, ops=ops)
            assert result["ok"] and result["dof_after"] == dof, result

        async def variables():
            data = await call("inspect_model", target="variables", limit=5000)
            rows = data["projection"]["variables"]
            assert len(rows) == data["total"]
            return {v["name"]: v["value"] for v in rows}

        assert (await resource("status"))["alive"]
        topology = await resource("topology")
        assert len(topology["units"]) == len(topology["arcs"]) == 13
        assert (await call("run_diagnostics", checks=["dm"]))["report"]["dof"] == 0
        await call("initialize_flowsheet", strategy="hook")
        await call("solve_flowsheet", mode="simulate")
        values = await variables()
        base = check_values(values, ref["act1"])
        await call("snapshot_manage", action="save", name="base")
        export = await call("export_python", verify=True)
        print(export)
        assert export["verified"] and export["max_relative_error"] < 1e-8

        check_standalone(export["path"], values)

        await patch(1, dict(op="unfix_spec", target=FEED))
        report = (await call("run_diagnostics", checks=["dm"]))["report"]
        assert report["dof"] == 1 and report["unit_overlays"]["M101"]["uc"]
        assert any(
            "fs.M101." in var
            for block in report["dm"]["underconstrained"]
            for var in block["variables"]
        )
        flip = ref["act2"]["rate_flip"]
        await patch(0, dict(op="set_spec", target=PRODUCT, value=flip["target_mol_s"]))
        await call("solve_flowsheet", mode="simulate", pipeline="direct")
        flipped = await variables()
        check_values(flipped, flip)
        assert flipped[TOLUENE] == pytest.approx(flip["toluene_mol_s"], rel=1e-6)
        await patch(
            0,
            dict(op="remove_spec", target=PRODUCT),
            dict(op="remove_spec", target=FEED),
        )
        await call("snapshot_manage", action="restore", name="base")
        check_values(await variables(), ref["act1"])

        await patch(6, dict(op="set_mode", mode="optimize"))
        opt = (await call("solve_flowsheet", mode="optimize", pipeline="direct"))["run"]
        assert opt["objective"] * 1e6 == pytest.approx(
            ref["act3"]["annual_profit"], rel=1e-6
        )
        eq = await call(
            "inspect_model", target="equations", filters={"name": "loss_max"}
        )
        [constraint] = eq["projection"]["equations"]
        assert constraint["name"] == "fs.loss_max" and constraint["dual"] is not None
        # Studio maximizes millions of USD/year.
        dual = constraint["dual"] * 1e6
        print("Optimal profit and loss dual", opt["objective"] * 1e6, dual)
        assert opt["objective"] * 1e6 > base
        assert abs(dual / ref["act3"]["kkt"]["dual"] - 1) < 0.05
        points = ref["act3"]["pareto"]
        sweep = dict(
            constraint="fs.loss_max", epsilons=[p["cap_mol_s"] for p in points]
        )
        run = (await call("solve_flowsheet", mode="optimize", sweep=sweep))["run"]
        assert len(run["pareto"]) == 8
        saved = (await call("snapshot_manage", action="list"))["snapshots"]
        summaries = {item["name"]: item["solve_summary"] for item in saved}
        assert len({point["snapshot"] for point in run["pareto"]}) == 8
        previous = float("inf")
        for point, expected in zip(run["pareto"], points, strict=True):
            assert point["status"] == "converged"
            assert point["epsilon"] == expected["cap_mol_s"]
            profit = point["objective"] * 1e6
            print(point["epsilon"], profit)
            assert profit <= previous
            assert profit == pytest.approx(expected["annual_profit"], rel=1e-6)
            previous = profit
            assert summaries[point["snapshot"]] == point
        duplicate = await client.call_tool(
            "snapshot_manage", {"action": "save", "name": run["pareto"][0]["snapshot"]}
        )
        assert "already exists" in duplicate.structured_content["error"]["message"]
