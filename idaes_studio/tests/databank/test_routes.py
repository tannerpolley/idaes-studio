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
import pytest

from idaes_studio.databank.contracts import (
    CompoundDetail,
    CompoundPage,
    DatabankInfo,
    Packages,
    ValidationResult,
)
from idaes_studio.tests.server.test_server import client_for, post
from idaes_studio.workspace import init_project


@pytest.mark.integration
def test_routes(studio_project_dir):
    init_project(studio_project_dir)
    with client_for(studio_project_dir) as api:
        base = "/api/databank/"
        assert api.get(base + "info", headers={"Authorization": ""}).status_code == 401
        info = DatabankInfo.model_validate(api.get(base + "info").json())
        assert len(info.methods) == 10
        page = CompoundPage.model_validate(
            api.get(
                base + "compounds", params=dict(q="H2O", family="Water", limit=1)
            ).json()
        )
        assert page.total == 1 and page.items[0].id == "water"
        assert api.get(base + "compounds?limit=201").status_code == 422
        detail = CompoundDetail.model_validate(api.get(base + "compounds/water").json())
        assert detail.properties and detail.liquid_data
        missing = api.get(base + "compounds/unlisted")
        assert (
            missing.status_code == 404
            and missing.json()["error"]["code"] == "UNKNOWN_COMPOUND"
        )
        assert (
            api.post(
                base + "validate",
                json={"spec": {"method": "unknown", "components": []}},
            ).status_code
            == 422
        )
        result = ValidationResult.model_validate(
            post(
                api,
                "databank/validate",
                spec={"method": "nrtl", "components": ["water", "ethanol"]},
            )
        )
        assert result.ok and result.spec.version == info.version
        assert (
            result.config["$databank"] == result.spec
            and result.bips[0].cells["alpha"].origin == "databank"
        )
        op = dict(
            op="add_property_package",
            name="thermo",
            type_id=result.type_id,
            config=result.model_dump(mode="json")["config"],
        )
        assert post(api, "patch", expected_rev=0, ops=[op])["rev"] == 1
        listed = Packages.model_validate(api.get(base + "packages").json())
        assert listed.rev == 1 and [(p.name, p.spec) for p in listed.packages] == [
            ("thermo", result.spec)
        ]
