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
"""Older HDA projects and cached layouts show the transfer their hooks really make."""

import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from pathlib import Path

import pytest

pytest.importorskip("pydantic", minversion="2")

from idaes_studio.examples import cache, catalog
from idaes_studio.server.service import StudioService
from idaes_studio.workspace import (
    FlowsheetDocument,
    init_project,
    list_project_files,
    load_flowsheet,
    save_flowsheet_atomic,
)

TEMPLATE = Path(catalog.__file__).parent / "hda_membrane"
SHIPPED = load_flowsheet(TEMPLATE / "flowsheet.yaml").canvas["transfers"]
ROUTE = [{"x": 880, "y": 420}, {"x": 940, "y": 300}, {"x": 1000, "y": 240}]
DUTIES = {
    "energy__H101__heat_duty": {"x": 380, "y": 470},
    "energy__F102__heat_duty": {"x": 1010, "y": 690},
}
# What the canvas saves: flat coordinates beside the template's nested positions.
LAYOUT = {"M101": {"x": 180, "y": 400}, **DUTIES, "stream_routes": {"a05": ROUTE}}
UNIT_PORTS = """import pyomo.environ as pyo
from pyomo.network import Port
def post_build(m):
    for name in ("F101", "F102"):
        block = pyo.Block()
        m.fs.add_component(name, block)
        block.inlet, block.liq_outlet = Port(), Port()
"""


def legacy_canvas():
    canvas = deepcopy(load_flowsheet(TEMPLATE / "flowsheet.yaml").canvas)
    del canvas["transfers"]
    # Coordinates shipped before the template declared its transfer.
    canvas["positions"].update(
        C102={"x": 400, "y": 0},
        F102={"x": 1000, "y": 520},
        BENZ={"x": 1200, "y": 420},
        TOL_BOT={"x": 1200, "y": 620},
    )
    return {**canvas, **deepcopy(LAYOUT)}


def make_legacy(project, **canvas):
    doc = load_flowsheet(project / "flowsheet.yaml")
    canvas = {**legacy_canvas(), **canvas}
    save_flowsheet_atomic(project, doc.model_copy(update={"canvas": canvas}))


def legacy_project(path, **canvas):
    init_project(path, template="hda_membrane")
    make_legacy(path, **canvas)
    return path


def files(project):
    # Leaves out .idaes-studio, where the server keeps its token and logs.
    paths = [project / name for name in list_project_files(project)]
    return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in paths}


@asynccontextmanager
async def studio(project):
    service = StudioService(project, enable_watcher=False)
    try:
        await service.start()
        yield service
    finally:
        await service.close()


async def drawn(service):
    return (await service.get_projection()).topology["canvas"]


@pytest.mark.component
def test_legacy_project_shows_its_transfer_without_being_rewritten(tmp_path):
    project = tmp_path / "legacy"
    init_project(project, template="hda_membrane")
    canvas = legacy_canvas()

    async def exercise():
        # Same files apart from the canvas, because struct_hash covers their times.
        async with studio(project) as service:
            reference = await service.get_projection()
        make_legacy(project)

        before = files(project)
        async with studio(project) as service:
            view = await service.get_projection()
            assert files(project) == before
            assert view.topology["canvas"] == {**canvas, "transfers": SHIPPED}
            (transfer,) = view.topology["canvas"]["transfers"]
            assert transfer["source"] == "F101.liq_outlet"
            assert transfer["destination"] == "F102.inlet"
            assert len(view.topology["arcs"]) == 13
            assert view.topology["arcs"] == reference.topology["arcs"]
            assert (view.struct_hash, view.dof) == (
                reference.struct_hash,
                reference.dof,
            )
            for field in ("variables", "equations"):
                assert getattr(view, field) == getattr(reference, field)
            assert view.topology["solver"] == reference.topology["solver"]
            assert service.document.canvas == canvas

            layout = {
                "R101": {"x": 640, "y": 330},
                "stream_routes": {"a05": ROUTE, "a13": ROUTE[:2]},
            }
            await service.apply_flowsheet_patch(
                expected_rev=service.rev,
                ops=[dict(op="update_canvas_layout", layout=layout)],
            )
            edited = {**canvas, **layout}
            assert await drawn(service) == {**edited, "transfers": SHIPPED}
        # The compatibility line is drawn, never saved.
        assert load_flowsheet(project / "flowsheet.yaml").canvas == edited

        before = files(project)
        async with studio(project) as service:
            view = await service.get_projection()
            assert view.topology["canvas"] == {**edited, "transfers": SHIPPED}
            assert len(view.topology["arcs"]) == 13
        assert files(project) == before

    asyncio.run(exercise())


@pytest.mark.component
def test_example_layout_cache_keeps_layout_but_not_transfers(tmp_path, monkeypatch):
    monkeypatch.setenv("IDAES_STUDIO_EXAMPLE_CACHE", str(tmp_path / "cache"))
    stale = [{"source": "R101.outlet", "destination": "BENZ.inlet", "note": "Old"}]
    canvas = legacy_canvas()
    by_id = {r.id: r for r in catalog.recipes()}
    for number, cached in enumerate((canvas, {**canvas, "transfers": stale})):
        cache.write_canvas("hda_membrane", cached)
        doc = catalog.stage(by_id["hda_membrane"], tmp_path / f"hda{number}")
        assert doc.canvas == {**canvas, "transfers": SHIPPED}
        saved = load_flowsheet(tmp_path / f"hda{number}/flowsheet.yaml")
        assert saved.canvas == doc.canvas
    layout = {"positions": {"M01": {"x": 1, "y": 2}}, "stream_routes": {}}
    cache.write_canvas("btx_demo", {**layout, "transfers": stale})
    assert catalog.stage(by_id["btx_demo"], tmp_path / "btx").canvas == layout

    project = tmp_path / "project"
    init_project(project)

    async def exercise():
        async with studio(project) as service:
            for cached in (canvas, {**canvas, "transfers": stale}):
                cache.write_canvas("hda_membrane", cached)
                await service.load_example(id="hda_membrane")
                assert await drawn(service) == {**canvas, "transfers": SHIPPED}
            await service.load_example(id="btx_demo")
            assert await drawn(service) == layout

    asyncio.run(exercise())


@pytest.mark.component
@pytest.mark.parametrize(
    "declared",
    [[], [{"source": "R101.outlet", "destination": "BENZ.inlet", "note": "Mine"}]],
)
def test_explicit_transfers_are_the_projects_own(tmp_path, declared):
    project = legacy_project(tmp_path / "legacy", transfers=declared)

    async def exercise():
        async with studio(project) as service:
            assert (await drawn(service))["transfers"] == declared

    asyncio.run(exercise())


@pytest.mark.component
def test_overlay_follows_the_loaded_hooks(tmp_path):
    project = legacy_project(tmp_path / "legacy")
    hooks = project / "hooks.py"

    async def exercise():
        async with studio(project) as service:
            hooks.write_bytes(hooks.read_bytes() + b"\n# Edited\n")
            await service.apply_flowsheet_patch(
                expected_rev=service.rev,
                ops=[
                    dict(op="update_canvas_layout", layout={"H101": {"x": 1, "y": 2}})
                ],
            )
            assert (await drawn(service))["transfers"] == SHIPPED
            await service.reload_workspace()
            view = await service.get_projection()
            assert {"F101", "F102"} <= view.topology["units"].keys()
            assert "transfers" not in view.topology["canvas"]
        # The changed hook also gets nothing on a fresh open.
        async with studio(project) as service:
            assert "transfers" not in await drawn(service)
            hooks.write_bytes((TEMPLATE / "hooks.py").read_bytes())
            await service.reload_workspace()
            assert (await drawn(service))["transfers"] == SHIPPED

    asyncio.run(exercise())


@pytest.mark.component
def test_similar_unit_names_do_not_imply_a_transfer(studio_project_dir):
    init_project(studio_project_dir)
    (studio_project_dir / "hooks.py").write_text(UNIT_PORTS)

    async def exercise():
        async with studio(studio_project_dir) as service:
            view = await service.get_projection()
            ports = {k: v["ports"] for k, v in view.topology["units"].items()}
            assert ports == {
                "F101": ["inlet", "liq_outlet"],
                "F102": ["inlet", "liq_outlet"],
            }
            # Only the hook's identity is missing: the same ports would qualify.
            shown = catalog.display_canvas(service.document, view.topology, SHIPPED)
            assert shown["transfers"] == SHIPPED
            assert "transfers" not in view.topology["canvas"]

    asyncio.run(exercise())


@pytest.mark.unit
def test_only_free_matching_ports_are_joined():
    def topology(arcs=(), **ports):
        ports = {"F101": ["inlet", "liq_outlet"], "F102": ["inlet"], **ports}
        return {
            "units": {name: {"ports": p} for name, p in ports.items()},
            "arcs": {
                f"a{i}": {"source": s, "destination": d}
                for i, (s, d) in enumerate(arcs)
            },
        }

    def shown(doc, topology, transfers=SHIPPED):
        return catalog.display_canvas(doc, topology, transfers).get("transfers")

    bare = FlowsheetDocument()
    assert shown(bare, topology()) == SHIPPED
    prefixed = [{"source": "fs.F101.liq_outlet", "destination": "fs.F102.inlet"}]
    assert shown(bare, topology(), prefixed) == prefixed
    assert shown(bare, topology(F102=[])) is None
    assert shown(bare, {"units": {}, "arcs": {}}) is None
    reverse = [{"source": "F102.inlet", "destination": "F101.liq_outlet"}]
    assert shown(bare, topology(), reverse) is None
    for ends in (("F101.liq_outlet", "X.inlet"), ("X.outlet", "F102.inlet")):
        arc = dict(zip(("source", "destination"), ends))
        assert shown(FlowsheetDocument(arcs={"a": arc}), topology()) is None
        live = [tuple("fs." + end for end in ends)]
        assert shown(bare, topology(live)) is None
    shown(bare, topology())[0]["note"] = "changed"
    assert shown(bare, topology()) == SHIPPED


@pytest.mark.unit
def test_hooks_are_identified_without_running_them(tmp_path, monkeypatch):
    ran = tmp_path / "ran"
    bomb = f"open({str(ran)!r}, 'w').close()\nraise RuntimeError\n".encode()
    # A template whose own hook would also leave a trace if it were executed.
    template = tmp_path / "template"
    template.mkdir()
    (template / "hooks.py").write_bytes(bomb)
    transfers = deepcopy(SHIPPED)
    save_flowsheet_atomic(template, FlowsheetDocument(canvas={"transfers": transfers}))
    bare = tmp_path / "bare"
    bare.mkdir()
    save_flowsheet_atomic(bare, FlowsheetDocument())
    entries = [
        catalog.Recipe(w.name, "", "", "", "", "", workspace=str(w))
        for w in (bare, template)
    ]
    monkeypatch.setattr(catalog, "recipes", lambda: entries)

    project = tmp_path / "project"
    project.mkdir()
    assert catalog.shipped_transfers(project) == []
    hooks = project / "hooks.py"
    hooks.write_bytes(bomb)
    assert catalog.shipped_transfers(project) == SHIPPED
    hooks.write_bytes(bomb + b"def broken(:\n")
    assert catalog.shipped_transfers(project) == []
    hooks.unlink()
    hooks.symlink_to(template / "hooks.py")
    assert catalog.shipped_transfers(project) == []
    assert not ran.exists()
