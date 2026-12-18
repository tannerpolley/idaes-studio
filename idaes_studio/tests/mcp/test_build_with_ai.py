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
"""Editable plans, provider fallback and atomic builds over MCP."""

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("fastmcp")
from idaes.models.properties.modular_properties.eos.ceos import cubic_roots_available
from idaes_studio.chat import providers
from idaes_studio.chat.planner import plan_builtin, CAPABILITIES
from idaes_studio.contracts.mcp_io import ChatToolCall
from idaes_studio.tests.server.test_server import client_for, post
from idaes_studio.workspace import init_project

NAMES = {
    "C101": "Recycle Compressor",
    "C102": "Recovery Compressor",
    "H101": "Reactor Preheater",
    "T_FEED": "Toluene Feed",
}
MESSAGE = "Add a cooler after the Recycle Compressor"


@pytest.mark.integration
@pytest.mark.skipif(not cubic_roots_available(), reason="Requires IDAES cubic roots")
def test_atomic_build(tmp_path, monkeypatch):
    project = tmp_path / "hda"
    init_project(project, template="hda_membrane")
    with client_for(project) as client:
        service = client.app.state.service
        view = client.portal.call(service.get_projection)

        def builtin(message):
            return plan_builtin(message, service.document, view, NAMES)

        assert builtin("set the Reactor Preheater outlet temperature to 600 °C").ops[
            0
        ].value == pytest.approx(873.15)
        feed = builtin("change Toluene Feed pressure to 9 bar")
        assert feed.ops[0].value == 900000
        assert "fixed specification" in feed.assumptions[0].note
        heater = builtin("Add a heater after the Recycle Compressor")
        assert heater.assumptions[0].value == 50000
        assert "heating duty" in heater.assumptions[0].note
        outlet = builtin(MESSAGE + " to 300 K")
        assert outlet.assumptions[0].value == 300
        assert "outlet temperature" in outlet.assumptions[0].note
        assert builtin(MESSAGE + " with duty of 0 W").assumptions[0].value == 0
        assert "Which flow" in builtin("set Toluene Feed flow to 1 mol/s")
        assert "not fixed" in builtin("set Reactor Preheater heat duty to 3 kW")
        ambiguous = builtin("add a heater before the compressor")
        assert (
            "Recycle Compressor" in ambiguous
            and "Recovery Compressor" in ambiguous
            and "C101" not in ambiguous
        )
        assert builtin("hello") == CAPABILITIES
        plan = post(
            client, "chat/plan", provider="builtin", message=MESSAGE, names=NAMES
        )["plan"]
        preview = plan["preview"]
        assert (
            preview["ok"]
            and preview["dry_run"]
            and preview["dof_before"] == preview["dof_after"] == 0
        )
        remove, unit, inlet, outlet, spec, layout = plan["ops"]
        assert remove["name"] == "a07" and unit["name"] == "cooler_1"
        assert unit["config"]["property_package"] == {"$ref": "gas"}
        assert (inlet["source"], inlet["destination"]) == (
            "C101.outlet",
            "cooler_1.inlet",
        )
        assert (outlet["source"], outlet["destination"]) == (
            "cooler_1.outlet",
            "M101.recycle",
        )
        assert spec["target"] == "cooler_1.heat_duty[0]" and spec["value"] == -50000
        assert "cooling duty" in plan["assumptions"][0]["note"]
        assert "no pressure drop" in plan["assumptions"][0]["note"]
        positions = layout["layout"]["positions"]
        assert len(positions) == 14
        cooler = positions["cooler_1"]
        assert cooler["y"] < min(positions[n]["y"] for n in ("C101", "M101"))
        for name, pos in service.document.canvas["positions"].items():
            assert positions[name] == pos
            assert (
                abs(cooler["x"] - pos["x"]) >= 180 or abs(cooler["y"] - pos["y"]) >= 140
            )
        for bad_index in (0, len(plan["ops"])):
            bad = dict(
                plan, assumptions=[dict(plan["assumptions"][0], op_index=bad_index)]
            )
            assert (
                client.post("/api/chat/plan/preview", json={"plan": bad}).status_code
                == 422
            )
        body = dict(plan=plan, values={"duty": -2000})
        assert post(client, "chat/plan/preview", **body)["rev"] == 0
        assert post(client, "chat/build", **body)["rev"] == 1
        assert len(service.document.units) == 14
        assert service.document.specs[-1].value == -2000
        assert plan["ops"][4]["value"] == -50000
        assert client.get("/api/status").json()["undo_depth"] == 1
        activity = client.get("/api/activity").json()
        assert (
            len(
                [
                    a
                    for a in activity
                    if a["actor"].startswith("chat:builtin")
                    and a["type"] == "activity_logged"
                ]
            )
            == 1
        )
        stale = client.post("/api/chat/build", json=body)
        assert (
            stale.status_code == 409 and stale.json()["error"]["code"] == "REV_CONFLICT"
        )
        assert "cooler_1" in client.get("/api/model").json()["topology"]["units"]
        undone = post(client, "undo")
        restored = client.get("/api/model").json()
        assert restored["rev"] == undone["rev"] == 2
        assert restored["state_seq"] == undone["state_seq"]
        assert restored["topology"]["units"] == view.topology["units"]
        assert len(service.document.units) == 13
        assert client.get("/api/status").json()["redo_depth"] == 1

        class Fake:
            async def stream(self, messages, tools):
                assert tools[0].name == "propose_build_plan"
                if emit:
                    draft = builtin("change Toluene Feed pressure to 9 bar")
                    yield ChatToolCall(
                        type="tool_call",
                        call_id="test",
                        name=tools[0].name,
                        arguments=draft.model_dump(
                            include={"summary", "ops", "assumptions", "changes"}
                        ),
                    )

        monkeypatch.setattr(providers, "get_provider", lambda *args: Fake())
        for emit in (True, False):
            result = post(
                client,
                "chat/plan",
                provider="anthropic",
                message="change Toluene Feed pressure to 9 bar",
                names=NAMES,
            )
            assert result["plan"]["planner"] == ("anthropic" if emit else "builtin")
            assert ("unavailable" in result["message"]) == (not emit)
