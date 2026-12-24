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

from dataclasses import asdict, replace
import gzip
from hashlib import sha256
import json
import subprocess
import sys
import time

import pytest
from pyomo.environ import Var

from idaes_studio.databank import epcsaft_store
from idaes_studio.examples import catalog, cache, ecosystem
from idaes_studio.contracts.kernel_msgs import KernelRequest
from idaes_studio.kernel.session import KernelSession
from idaes_studio.kernel.solver_runtime import SolverRuntime
from idaes_studio.workspace import init_project, load_flowsheet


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


def _call(session, method, **params):
    reply = session.handle(
        KernelRequest(type="request", request_id=method, method=method, params=params)
    )
    assert reply.ok, reply.error
    return reply.result


@pytest.mark.unit
def test_solver_options_change_only_their_own_cache_key():
    """Adding the field must not discard the cached solutions of other examples."""
    for recipe in catalog.recipes():
        data = asdict(recipe)
        del data["category"], data["objective_units"], data["solver_options"]
        before = sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
        assert (cache._key(recipe) == before) is (not recipe.solver_options), recipe.id
        assert (
            cache._key(replace(recipe, objective_units={"dummy": "kg/s"}))
            == cache._key(recipe)
        ), recipe.id


@pytest.mark.component
def test_user_solver_options_override_the_example(tmp_path, monkeypatch):
    recipe = replace(
        catalog.CORE[1], solver_options={"bound_push": 1e-10, "max_iter": 200}
    )
    catalog.stage(recipe, tmp_path)
    used = []

    def primary(self, m, *, options=None, **kwargs):
        used.append(options)
        return "converged"

    monkeypatch.setattr(SolverRuntime, "primary", primary)
    session = KernelSession(tmp_path)
    try:
        _call(session, "solve_flowsheet", pipeline="direct")
        _call(
            session, "solve_flowsheet", pipeline="direct", options={"bound_push": 1e-4}
        )
        saved = {"bound_push": 1e-6, "max_iter": 200}
        _call(
            session,
            "apply_flowsheet_patch",
            expected_rev=session.rev,
            ops=[dict(op="update_solver_config", config={"options": saved})],
        )
    finally:
        session.close()
    session = KernelSession(tmp_path)
    try:
        _call(session, "solve_flowsheet", pipeline="direct")
    finally:
        session.close()
    assert used == [recipe.solver_options, {"bound_push": 1e-4, "max_iter": 200}, saved]


@pytest.mark.integration
@pytest.mark.parametrize(
    "recipe_id", ["asm1_flowsheet", "asm2d_flowsheet", "asm2d_flowsheet_nopha"]
)
def test_opened_sludge_example_can_be_scaled(recipe_id):
    """Studio scales an opened example without initializing it.

    The scaler compares these coefficients with zero, which Pyomo refuses for an
    expression of parameters.
    """
    pytest.importorskip("watertap")
    m = catalog.run_recipe(recipe_id, "build")
    coefficients = m.fs.rxn_props.rate_reaction_stoichiometry
    assert coefficients
    assert all((c == 0) in (True, False) for c in coefficients.values())


@pytest.mark.integration
def test_phosphorus_removal_keeps_its_solved_start(tmp_path):
    """IPOPT must not push the near-zero reaction rates away from the solution.

    The direct pipeline leaves out Studio's scaling step, which WaterTAP 1.8 reactors
    can stop with an error of their own.
    """
    pytest.importorskip("watertap")
    recipe = next(r for r in catalog.recipes() if r.id == "asm2d_flowsheet")
    catalog.stage(recipe, tmp_path)
    assert load_flowsheet(tmp_path).solver == {"options": recipe.solver_options}
    session = KernelSession(tmp_path)
    try:
        for method, params in (
            ("initialize_flowsheet", {}),
            ("solve_flowsheet", {"pipeline": "direct"}),
        ):
            result = _call(session, method, timeout_s=120, **params)
            assert result["status"] == "converged", result
        treated = session.model.fs.Treated
        # Treated water in WaterTAP 1.8.0 test_asm2d_flowsheet.py, at its tolerance.
        assert treated.flow_vol[0].value == pytest.approx(0.20921, rel=1e-4)
        for component, expected in (("S_NH4", 1.3076e-5), ("S_PO4", 9.4822e-4)):
            concentration = treated.conc_mass_comp[0, component].value
            assert concentration == pytest.approx(expected, rel=1e-4)
    finally:
        session.close()


@pytest.mark.integration
def test_asm2d_scales_missing_reaction_factors_before_unit_scalers(tmp_path):
    """Fill missing reaction-rate and extent factors before CSTRScaler runs."""
    pytest.importorskip("watertap")
    from idaes.core.scaling import get_scaling_factor

    recipe = next(r for r in catalog.recipes() if r.id == "asm2d_flowsheet")
    catalog.stage(recipe, tmp_path)
    session = KernelSession(tmp_path)
    try:
        r1_rate = session.model.fs.R1.control_volume.reactions[0.0].reaction_rate["R1"]
        r1_vol = session.model.fs.R1.control_volume.volume[0.0]
        r5_ext = session.model.fs.R5.control_volume.rate_reaction_extent[0.0, "R1"]

        # Missing reaction-rate and extent factors are filled by magnitude before
        # unit scalers run, while WaterTAP's existing volume factor is preserved.
        pre_rate_sf = get_scaling_factor(r1_rate)
        assert pre_rate_sf is not None and pre_rate_sf > 1e5
        assert get_scaling_factor(r5_ext) is not None
        assert get_scaling_factor(r1_vol) == pytest.approx(0.01)

        # Studio's scaling pipeline keeps the magnitude factor instead of CSTRScaler's
        # 1e-3 default, and CSTR_InjectionScaler no longer skips R5..R7.
        result = _call(session, "solve_flowsheet", timeout_s=120)
        assert result["status"] == "converged", result
        stages = (result.get("run") or {}).get("stages") or []
        assert not any(stage.startswith("skip_scaler_R") for stage in stages), stages
        assert get_scaling_factor(r1_rate) == pytest.approx(pre_rate_sf)
        assert get_scaling_factor(r1_vol) == pytest.approx(0.01)

        # Explicit user scale_spec overrides survive and removing restores the recipe factor.
        target = "fs.R1.control_volume.reactions[0.0].reaction_rate[R1]"
        _call(
            session,
            "apply_flowsheet_patch",
            expected_rev=session.rev,
            ops=[dict(op="scale_spec", target=target, factor=500.0)],
        )
        assert get_scaling_factor(session.model.find_component(target)) == pytest.approx(
            500.0
        )
        _call(
            session,
            "apply_flowsheet_patch",
            expected_rev=session.rev,
            ops=[dict(op="remove_spec", target=target)],
        )
        assert get_scaling_factor(session.model.find_component(target)) == pytest.approx(
            pre_rate_sf
        )
    finally:
        session.close()


@pytest.mark.integration
@pytest.mark.parametrize("washed_out", [False, True])
def test_digestion_makes_methane(tmp_path, washed_out):
    """The digester equations also hold without the microbes that make methane.

    A converged solve is therefore not enough. Initialize must also recover a model
    that WaterTAP 1.8.0 has brought to that washed-out state. The direct pipeline leaves
    out Studio's scaling step, as in the phosphorus removal test.
    """
    pytest.importorskip("watertap")
    recipe = next(r for r in catalog.recipes() if r.id == "bsm2")
    catalog.stage(recipe, tmp_path)
    session = KernelSession(tmp_path)
    solve = ("solve_flowsheet", {"pipeline": "direct"})
    try:
        if washed_out:
            catalog._resolve(recipe.build.replace(":build", ":initialize_system"))(
                session.model
            )
            _call(session, solve[0], timeout_s=120, **solve[1])
        for method, params in (("initialize_flowsheet", {}), solve):
            result = _call(session, method, timeout_s=120, **params)
            assert result["status"] == "converged", result
        fs = session.model.fs
        assert fs.RADM.vapor_outlet.conc_mass_comp[0, "S_ch4"].value > 1
        assert fs.RADM.liquid_outlet.conc_mass_comp[0, "X_ac"].value > 0.1
        # Treated water in WaterTAP's test_full_WRRF_with_ASM1_ADM1.py before commit
        # 2a6ec81d, at its tolerance. The 1.8.0 test holds the state without methane.
        treated = fs.Treated.conc_mass_comp
        for component, expected in (
            ("S_I", 0.061909),
            ("X_BH", 0.010903),
            ("S_NH", 0.00091693),
        ):
            assert treated[0, component].value == pytest.approx(expected, rel=1e-3)
    finally:
        session.close()


@pytest.mark.integration
@pytest.mark.parametrize("recipe_id", ["bsm2_p_extension", "bsm2_electronp_no_biop"])
def test_phosphorus_digestion_state_can_last(tmp_path, recipe_id):
    """Convergence and WaterTAP 1.8.0's test values do not show a lasting state.

    The equations also hold without some digester microbes, although those would grow
    back, and with more stored polyphosphate than ASM2d allows. WaterTAP's build ends in
    such a state. A reopened project is solved without initialization, so the example's
    own build must already have left it, and Initialize must leave it again.
    """
    pytest.importorskip("watertap")
    recipe = next(r for r in catalog.recipes() if r.id == recipe_id)
    catalog.stage(recipe, tmp_path)
    session = KernelSession(tmp_path)

    def solve():
        result = _call(session, "solve_flowsheet", pipeline="direct", timeout_s=120)
        assert result["status"] == "converged", result
        assert session.projection.dof == 0
        fs = session.model.fs
        digester = fs.AD.liquid_outlet.conc_mass_comp
        for microbe in ("X_su", "X_aa", "X_fa", "X_c4", "X_pro", "X_h2"):
            assert digester[0, microbe].value > 0.05, microbe
        assert fs.AD.vapor_outlet.conc_mass_comp[0, "S_ch4"].value > 1
        for i in range(1, 8):
            reactor = getattr(fs, f"R{i}")
            assert reactor.component("polyphosphate_limit") is None
            outlet = reactor.outlet.conc_mass_comp
            limit = fs.rxn_props_ASM2D.K_MAX.value * outlet[0, "X_PAO"].value
            assert outlet[0, "X_PP"].value < limit, i

    try:
        solve()
        washed_out = catalog._resolve(recipe.build)(**recipe.build_kwargs)[0]
        assert washed_out.fs.AD.liquid_outlet.conc_mass_comp[0, "X_su"].value < 1e-6
        for var in session.model.component_data_objects(Var):
            if not var.fixed:
                value = washed_out.find_component(var.name).value
                var.set_value(value, skip_validation=True)
        result = _call(session, "initialize_flowsheet", timeout_s=120)
        assert result["status"] == "converged", result
        solve()
    finally:
        session.close()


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
