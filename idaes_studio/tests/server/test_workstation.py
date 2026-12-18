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
"""History and manifest cache across workstation changes."""

import pytest

pytest.importorskip("fastapi")
from .test_server import project, client_for, post


@pytest.mark.component
def test_history(project, monkeypatch):
    with client_for(project) as client:

        def check(value, undo, redo):
            status = client.get("/api/status").json()
            assert (status["undo_depth"], status["redo_depth"]) == (undo, redo)
            assert client.get("/api/model").json()["variables"][0]["value"] == value
            return status["rev"]

        def patch(rev, value, **kwargs):
            return post(
                client,
                "patch",
                expected_rev=rev,
                ops=[dict(op="set_spec", target="x", value=value)],
                **kwargs,
            )

        supervisor = client.app.state.service.supervisor
        original = supervisor.request
        calls = []

        async def record(method, *args, **kwargs):
            calls.append(method)
            return await original(method, *args, **kwargs)

        monkeypatch.setattr(supervisor, "request", record)
        assert client.get("/api/manifest").json()["rev"] == 0
        for i in range(3):
            patch(check(4 + i, i, 0), 5 + i)
        assert client.get("/api/manifest").json()["rev"] == 3
        assert calls.count("manifest") == 1
        for i in range(3):
            check(7 - i, 3 - i, i)
            post(client, "undo")
        check(4, 0, 3)
        empty = client.post("/api/undo")
        assert (
            empty.status_code == 422
            and empty.json()["error"]["message"] == "Nothing to undo"
        )
        assert post(client, "redo")["diff_summary"] == {"redo": True}
        rev = check(5, 1, 2)
        patch(rev, 8, dry_run=True)
        post(
            client,
            "patch",
            expected_rev=rev,
            ops=[dict(op="update_canvas_layout", layout={"positions": {}})],
        )
        patch(check(5, 1, 2), 9)
        check(9, 2, 0)
        post(client, "reload")
        check(9, 0, 0)


@pytest.mark.component
def test_solver_config_published_and_preserved(project):
    with client_for(project) as client:
        model = client.get("/api/model").json()
        assert model["topology"]["solver"] == {}
        rev = model["rev"]
        post(
            client,
            "patch",
            expected_rev=rev,
            ops=[
                dict(
                    op="update_solver_config",
                    config={
                        "name": "ipopt",
                        "options": {
                            "tol": 1e-10,
                            "bound_relax_factor": 1e-10,
                            "max_iter": 200,
                        },
                    },
                )
            ],
        )
        solver = client.get("/api/model").json()["topology"]["solver"]
        assert solver == {
            "name": "ipopt",
            "options": {
                "tol": 1e-10,
                "bound_relax_factor": 1e-10,
                "max_iter": 200,
            },
        }
        rev = client.get("/api/status").json()["rev"]
        post(
            client,
            "patch",
            expected_rev=rev,
            ops=[
                dict(
                    op="update_solver_config",
                    config={
                        "options": {
                            **solver["options"],
                            "max_iter": 500,
                            "tol": 1e-8,
                        }
                    },
                )
            ],
        )
        updated = client.get("/api/model").json()["topology"]["solver"]
        assert updated == {
            "name": "ipopt",
            "options": {
                "tol": 1e-8,
                "bound_relax_factor": 1e-10,
                "max_iter": 500,
            },
        }
