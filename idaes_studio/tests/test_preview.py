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
"""Exercise preview geometry, safe SVG output and example grouping."""

from collections import defaultdict
import re
from xml.etree import ElementTree

import pytest

from idaes.studio.examples import catalog, preview

pytestmark = pytest.mark.unit


def topology(names, *edges):
    return {
        "units": {name: {"type_id": "demo:Unit"} for name in names},
        "arcs": {
            str(i): {"source": f"fs.{a}.outlet", "destination": f"fs.{b}.inlet"}
            for i, (a, b) in enumerate(edges)
        },
    }


def test_single_unit(tmp_path):
    model = topology(["unit"])
    svg = preview.write(tmp_path, model).read_text()
    root = ElementTree.fromstring(svg)
    assert root.get("viewBox") == "-120 -60 240 120"
    assert root[-1].get("d").count("M") == 2
    model["units"]["unit"]["ports"] = ["outlet"]
    assert ElementTree.fromstring(preview.render(model))[-1].get("d").count("M") == 1


def test_disconnected_stubs():
    root = ElementTree.fromstring(preview.render(topology("abcdefgh")))
    rows = defaultdict(list)
    for segment in root[0][-1].get("d").split("M")[1:]:
        x, y, u, v = map(int, re.findall(r"-?\d+", segment))
        assert y == v
        rows[y].append((x, u))
    assert len(rows) == 2
    for segments in rows.values():
        segments.sort()
        assert len(segments) == 8
        for outlet, inlet in zip(segments[1::2], segments[2::2]):
            assert inlet[0] - outlet[1] >= 20


def test_long_chain():
    names = [f"unit{i}" for i in range(20)]
    model = topology(names, *zip(names, names[1:]))
    svg = preview.render(model)
    root = ElementTree.fromstring(svg)
    _, _, width, height = map(int, root.get("viewBox").split())
    assert width / height <= 3.5
    assert len(svg.encode()) <= 24000
    for element in root.iter():
        assert element.tag.split("}")[-1] in {"svg", "g", "rect", "circle", "path"}

    # The wrap runs between rows, never below the last row with the recycles.
    rows = {int(g.get("transform").split()[1][:-1]) for g in root[0][:-1]}
    assert len(rows) == 2
    ys = {int(y) for y in re.findall(r"[ML]-?\d+ (-?\d+)", root[0][-1].get("d"))}
    assert len(ys) == 3 and min(ys) == min(rows) and max(ys) == max(rows)


def test_nested_graph():
    model = topology(
        ["fg_translate"],
        ("gt.a", "fg_translate"),
        ("gt.b", "fg_translate"),
        ("fg_translate", "hrsg.a"),
        ("hrsg.b", "st.a"),
        ("st.b", "hrsg.b"),
        ("gt.a", "st.a"),
        ("st.a", "gt.b"),
        ("st.hp_stages[1]", "st.hp_stages[2]"),
    )
    nodes, edges = preview.graph(model)
    assert nodes == {
        "gt": "group",
        "fg_translate": "unit",
        "hrsg": "group",
        "st": "group",
    }
    assert len(edges) == 6 and edges == sorted(set(edges))
    assert all(a != b for a, b in edges)
    assert "hp_stages[7]" in preview.graph(topology([], ("hp_stages[7]", "st")))[0]


def test_cycle():
    model = topology("abc", ("a", "b"), ("b", "c"), ("c", "a"))
    svg = preview.render(model)
    root = ElementTree.fromstring(svg)
    streams = root[0][-1].get("d")
    ys = [int(y) for y in re.findall(r"[ML]-?\d+ (-?\d+)", streams)]
    assert max(ys) > 15 and ys.count(max(ys)) == 2
    for mapping in model.values():
        items = list(mapping.items())
        mapping.clear()
        mapping.update(reversed(items))
    assert preview.render(model) == svg


def test_canvas():
    model = topology("ab", ("a", "b"))
    automatic = preview.render(model)
    points = {"a": {"x": 3, "y": 0}}
    assert preview.render(model, points) == automatic
    for y in (None, "0", float("inf"), float("nan"), 0):
        points["b"] = {"x": 3, "y": y}
        assert preview.render(model, points) == automatic
    points["b"]["y"] = 0.1
    assert "translate(0 40)" in preview.render(model, points)


def test_svg():
    hostile = '"><script>alert(1)</script>'
    model = topology([hostile] + [str(i) for i in range(31)])
    model["units"][hostile]["type_id"] = hostile
    svg = preview.render(model)
    assert len(svg.encode()) <= 24000
    assert hostile not in svg
    for element in ElementTree.fromstring(svg).iter():
        assert element.tag.split("}")[-1] in {"svg", "g", "rect", "circle", "path"}
        assert not {"id", "href", "style"}.intersection(element.attrib)


def test_taxonomy():
    projects = defaultdict(set)
    categories = defaultdict(set)
    counts = defaultdict(int)
    for recipe in catalog.recipes():
        projects[recipe.category].add(recipe.ecosystem)
        if recipe.verified:
            categories[recipe.ecosystem].add(recipe.category)
            counts[recipe.ecosystem] += 1
    assert all(len(p) == 1 for p in projects.values())
    for project, count in counts.items():
        if count >= 4:
            assert len(categories[project]) >= 2
