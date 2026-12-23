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

import shutil

import pytest

pytest.importorskip("fastapi")
from idaes_studio.workspace import load_flowsheet, save_flowsheet_atomic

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


TUNED = {"bound_relax_factor": 1e-10, "bound_push": 1e-9}


@pytest.mark.integration
@pytest.mark.skipif(not shutil.which("ipopt"), reason="Requires IPOPT")
@pytest.mark.parametrize(
    "saved, edited, options",
    [
        (
            {"name": "ipopt", "options": {"tol": 1e-7, **TUNED}},
            {"name": "ipopt", "options": {"tol": 1e-6, "max_iter": 50, **TUNED}},
            {"tol": 1e-6, "max_iter": 50, **TUNED},
        ),
        (
            {"tol": 1e-7, **TUNED},
            {"tol": 1e-6, "max_iter": 50, **TUNED},
            {"tol": 1e-6, "max_iter": 50, **TUNED},
        ),
        (
            {
                "writer_config": {"linear_presolve": False},
                "bound_relax_factor": 0,
                "tol": 1e-4,
                "options": {"tol": 1e-7},
            },
            {
                "writer_config": {"linear_presolve": False},
                "bound_relax_factor": 0,
                "options": {"tol": 1e-6, "max_iter": 50},
            },
            {"tol": 1e-6, "max_iter": 50, "bound_relax_factor": 0},
        ),
    ],
    ids=["nested", "flat", "mixed"],
)
def test_solver_edit_reaches_ipopt(project, saved, edited, options):
    """Apply the Solver Settings payload and read what IPOPT was given."""
    doc = load_flowsheet(project).model_copy(update={"solver": saved})
    save_flowsheet_atomic(project, doc)
    path = project / "flowsheet.yaml"

    def used(client, **fields):
        output = post(client, "solve", pipeline="direct", **fields)
        assert output["status"] == "converged", output
        job = project / ".idaes-studio" / "jobs" / output["job_id"]
        # IPOPT echoes its options before the banner.
        header = (job / "ipopt.log").read_text().split("***")[0]
        pairs = [line.split(": ")[-1].split("=") for line in header.splitlines()]
        return {
            pair[0].strip(): float(pair[1])
            for pair in pairs
            if len(pair) == 2 and pair[0].strip() != "max_cpu_time"
        }

    def check(client, solver):
        assert load_flowsheet(project).solver == solver
        assert client.get("/api/model").json()["topology"]["solver"] == solver

    def patch(client, **fields):
        op = dict(op="update_solver_config", config={"max_iter": 50, "tol": 1e-6})
        rev = client.get("/api/status").json()["rev"]
        post(client, "patch", expected_rev=rev, ops=[op], **fields)

    with client_for(project) as client:
        before = path.read_bytes()
        patch(client, dry_run=True)
        check(client, saved)
        expected = {**options, "tol": 1e-7}
        del expected["max_iter"]
        assert used(client) == expected
        assert path.read_bytes() == before
        patch(client)
        check(client, edited)
        post(client, "undo")
        check(client, saved)
        post(client, "redo")
        check(client, edited)
        assert used(client, options={"tol": 1e-5}) == {**options, "tol": 1e-5}
        check(client, edited)
    with client_for(project) as client:
        check(client, edited)
        assert used(client) == options
