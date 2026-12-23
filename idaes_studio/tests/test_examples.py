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
"""Verify gallery isolation, solve provenance and transactional project changes."""

from dataclasses import replace
import gzip
import json
import subprocess
import sys
import time

import pytest

from idaes_studio.databank import epcsaft_store
from idaes_studio.examples import catalog, cache, ecosystem
from idaes_studio.workspace import init_project


@pytest.mark.unit
def test_optional_gate(monkeypatch):
    recipe = replace(
        catalog.CORE[1], package="watertap", ecosystem="WaterTAP", id="water"
    )
    monkeypatch.setattr(
        ecosystem, "ECOSYSTEM", (recipe, replace(recipe, verified=False, id="pending"))
    )
    monkeypatch.setattr(
        catalog, "find_spec", lambda name: None if name == "watertap" else object()
    )
    assert recipe not in catalog.available()
    monkeypatch.setattr(catalog, "find_spec", lambda name: object())
    assert recipe in catalog.available()
    assert all(r.id != "pending" for r in catalog.available())


@pytest.mark.unit
@pytest.mark.parametrize("reason", [None, "Not installed."])
def test_epcsaft_gate(monkeypatch, tmp_path, reason):
    """An installed Engine that Studio cannot use must not offer its example."""
    engine = epcsaft_store.Capability(True, reason is None, reason)
    monkeypatch.setattr(epcsaft_store, "capability", lambda: engine)
    assert ("epcsaft_flash" in {r.id for r in catalog.available()}) is (reason is None)
    if reason:
        with pytest.raises(ValueError, match=reason):
            init_project(tmp_path / "p", template="epcsaft_flash")
        assert not (tmp_path / "p").exists()
    else:
        doc = init_project(tmp_path / "p", template="epcsaft_flash")
        assert set(doc.canvas["positions"]) == set(doc.units)
        assert (tmp_path / "p" / "README.md").is_file()


@pytest.mark.unit
def test_objective_labels_preserve_cached_solutions():
    recipe = next(r for r in catalog.CORE if r.id == "hda_membrane")
    assert cache._key(replace(recipe, objective_units={})) == cache._key(recipe)
    changed = replace(recipe, workspace="other_template")
    assert cache._key(changed) != cache._key(recipe)


@pytest.mark.unit
def test_server_import():
    pytest.importorskip("fastapi")
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
import idaes_studio.server
from idaes_studio.examples.catalog import available
available()
assert not {"watertap","prommis","idaes_examples"}.intersection(sys.modules)
""",
        ],
        check=True,
    )


@pytest.mark.integration
@pytest.mark.parametrize("recipe_id", ["hda_membrane", "btx_demo"])
def test_solved_example(tmp_path, monkeypatch, recipe_id):
    pytest.importorskip("fastapi")
    from .server.test_server import client_for, post

    monkeypatch.setenv("IDAES_STUDIO_EXAMPLE_CACHE", str(tmp_path / "cache"))
    recipe = next(r for r in catalog.CORE if r.id == recipe_id)
    meta = cache.build_entry(recipe)
    assert meta["termination"] == "optimal" and meta["dof"] == 0, meta
    assert cache.read_preview_path(recipe.id).read_text().startswith("<svg")
    assert cache.metadata(replace(recipe, category="Elsewhere")) == meta
    assert cache.metadata(replace(recipe, description="changed")) is None
    project = tmp_path / "project"
    init_project(project, name="Before")
    original = (project / "flowsheet.yaml").read_bytes()
    with client_for(project, enable_watcher=True) as client:
        service = client.app.state.service
        listing = client.get("/api/examples").json()["examples"]
        entry = next(e for e in listing if e["id"] == recipe.id)
        assert entry["solved"] and entry["preview"]
        url = f"/api/examples/{recipe.id}/preview"
        response = client.get(url)
        assert response.status_code == 200
        assert response.content == cache.read_preview_path(recipe.id).read_bytes()
        assert response.headers["content-type"] == "image/svg+xml"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["cache-control"] == "private, no-cache"
        assert response.headers["content-security-policy"] == (
            "default-src 'none'; style-src 'unsafe-inline'; sandbox"
        )
        for unknown in ("unknown", "..%2Fmeta.json"):
            assert client.get(f"/api/examples/{unknown}/preview").status_code == 404
        token = client.headers.pop("Authorization")
        assert client.get(url).status_code == 401
        client.headers["Authorization"] = token
        loaded = post(client, "examples/load", id=recipe.id)
        assert loaded["solved"] and loaded["missing"] == [], loaded
        assert (project / loaded["backup"] / "flowsheet.yaml").read_bytes() == original
        time.sleep(0.6)
        events = [
            e
            for e in service.hub.history
            if e.type in ("workspace_reloaded", "solve_finished")
        ]
        assert [e.type for e in events] == ["workspace_reloaded", "solve_finished"]
        assert (
            events[-1].status == "converged"
            and events[-1].job_id == "example:" + recipe.id
        )

        def stopped():
            post(client, "solve", pipeline="direct", timeout_s=0.001)
            event = client.get("/api/status").json()["last_finished"]
            assert event["status"] == "timeout"
            return event["results_rev"]

        assert stopped() == events[-1].results_rev == loaded["rev"]
        if recipe.id == "btx_demo":
            assert loaded["needs_layout"]
            canvas = {"positions": {"M01": {"x": 1, "y": 2}}}
            post(
                client,
                "patch",
                expected_rev=loaded["rev"],
                ops=[dict(op="update_canvas_layout", layout=canvas)],
            )
            assert cache.read_canvas(recipe.id) == canvas
            post(
                client,
                "patch",
                expected_rev=service.rev,
                ops=[dict(op="update_solver_config", config={"tol": 1e-7})],
            )
            assert service._example_id is None
            values = cache.read_values(recipe, meta)
            values["fs.M01.mixed_state[0.0].temperature"]["value"] += 1
            with gzip.open(
                cache.cache_dir(recipe.id) / "values.json.gz", "wt"
            ) as stream:
                json.dump(values, stream)
            changed = post(client, "examples/load", id=recipe.id)
            assert not changed["solved"] and not changed["needs_layout"]
            assert stopped() is None
            missing = "fs.M01.mixed_state[0.0].temperature"
            del values[missing]
            with gzip.open(
                cache.cache_dir(recipe.id) / "values.json.gz", "wt"
            ) as stream:
                json.dump(values, stream)
            partial = post(client, "examples/load", id=recipe.id)
            assert not partial["solved"] and partial["missing"] == [missing]


@pytest.mark.component
def test_failed_reload_rolls_back(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from .server.test_server import client_for

    monkeypatch.setenv("IDAES_STUDIO_EXAMPLE_CACHE", str(tmp_path / "cache"))
    project = tmp_path / "project"
    init_project(project, name="Before")
    (project / "snapshots/saved").write_text("saved")
    (project / "custom/model.py").write_text("x=1")
    before = {
        p.relative_to(project): p.read_bytes()
        for p in project.rglob("*")
        if p.is_file()
    }
    original = catalog.stage

    def broken(recipe, target):
        original(recipe, target)
        (target / "hooks.py").write_text(
            "def build_model(): raise RuntimeError('broken example')"
        )

    monkeypatch.setattr(catalog, "stage", broken)
    with client_for(project) as client:
        response = client.post("/api/examples/load", json={"id": "btx_demo"})
        assert response.is_error and "broken example" in response.text
        assert client.get("/api/status").json()["project"] == "Before"
        for name, content in before.items():
            assert (project / name).read_bytes() == content
