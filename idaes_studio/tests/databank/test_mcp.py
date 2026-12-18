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
import asyncio

import pytest

from idaes_studio.tests.mcp.test_mcp_and_chat import _client, _live
from idaes_studio.workspace import init_project


@pytest.mark.integration
def test_tools_patch_and_undo(studio_project_dir):
    init_project(studio_project_dir)

    async def exercise():
        async with (
            _live(studio_project_dir) as (app, api),
            _client(app.state.server_info["mcp_url"], studio_project_dir) as client,
        ):

            async def call(name, **args):
                return (await client.call_tool(name, args)).structured_content

            found = await call("databank_search", q="7732-18-5")
            assert found["items"][0]["id"] == "water"
            detail = await call("databank_compound", id="water")
            assert detail["cas"] == "7732-18-5" and detail["properties"]
            first = await call(
                "databank_validate_package",
                spec=dict(method="ideal", components=["water"], phases="V"),
            )
            assert first["ok"] and first["op"]["name"] == "thermo"
            heater = dict(
                op="add_unit",
                name="heater",
                type_id="idaes.models.unit_models:Heater",
                config={"property_package": {"$ref": "thermo"}},
            )
            added = await call(
                "apply_flowsheet_patch", expected_rev=0, ops=[first["op"], heater]
            )
            assert added["rev"] == 1, added
            second = await call(
                "databank_validate_package",
                spec=dict(method="iapws95", components=["water"]),
            )
            replaced = await call(
                "apply_flowsheet_patch",
                expected_rev=1,
                ops=[dict(op="remove_property_package", name="thermo"), second["op"]],
            )
            assert replaced["rev"] == 2, replaced

            async def packages():
                return (await api.get("/api/databank/packages")).json()["packages"]

            assert (await packages())[0]["spec"]["method"] == "iapws95"
            assert (await api.post("/api/undo")).json()["rev"] == 3
            assert (await packages())[0]["spec"]["method"] == "ideal"
            assert (await api.post("/api/undo")).json()["rev"] == 4
            assert await packages() == []

    asyncio.run(exercise())
