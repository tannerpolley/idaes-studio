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
"""Small standalone SVG diagrams from Studio's projected topology."""

from collections import defaultdict
from itertools import combinations
import math
from pathlib import Path


def graph(topology):
    """Collapse nested flowsheets to their top-level components."""
    nodes = {
        name: unit.get("type_id", "").split(":")[-1].lower()
        for name, unit in topology["units"].items()
    }
    edges = set()
    for arc in topology["arcs"].values():
        a, b = (
            arc[key].removeprefix("fs.").split(".", 1)[0]
            for key in ("source", "destination")
        )
        nodes.setdefault(a, "group")
        nodes.setdefault(b, "group")
        if a != b:
            edges.add((a, b))
    return dict(sorted(nodes.items())), sorted(edges)


# Keywords, horizontal half-width, symbol centered on the origin.
_BOX = '<rect x="-12" y="-9" width="24" height="18"/>'
_SYMBOLS = (
    ("feed product", 12, '<path d="M-12 -7H5L12 0 5 7H-12Z"/>'),
    ("mixer splitter separator", 9, '<path d="M-9 0L0 -9 9 0 0 9Z"/>'),
    (
        "flash drum tank settler clarifier thickener",
        8,
        '<rect x="-8" y="-12" width="16" height="24" rx="7"/>',
    ),
    (
        "column tray absorber stripper",
        6,
        '<rect x="-6" y="-15" width="12" height="30" rx="5"/><path d="M-6 -5H6M-6 5H6"/>',
    ),
    (
        "heat cooler exchanger boiler economizer superheater reheater waterwall condenser evaporator",
        11,
        '<circle r="11"/><path d="M-11 0H-6L-3 -6 3 6 6 0H11"/>',
    ),
    (
        "pump compressor fan blower pressurechanger",
        12,
        '<path d="M-12 -11L12 -6V6L-12 11Z"/>',
    ),
    ("turbine expander", 12, '<path d="M-12 -6L12 -11V11L-12 6Z"/>'),
    (
        "membrane osmosis ro nanofiltration electrodialysis diafiltration distillation",
        12,
        _BOX + '<path d="M-12 9L12 -9"/>',
    ),
    (
        "bed adsorption exchange gac",
        12,
        _BOX + '<path d="M-12 3L-4 -9M-8 9L4 -9M0 9L12 -9M8 9L12 3"/>',
    ),
    ("reactor cstr pfr digester crystallizer leach", 12, _BOX + '<circle r="6"/>'),
    ("translator junction valve", 10, '<path d="M-10 -7L10 7V-7L-10 7Z"/>'),
)


def _symbol(kind):
    if kind == "group":
        return 17, '<rect x="-17" y="-13" width="34" height="26"/>' + _BOX
    for words, width, shape in _SYMBOLS:
        if any(word in kind for word in words.split()):
            return width, shape
    return 12, _BOX


def _layered(nodes, edges):
    outgoing = defaultdict(list)
    targets = set()
    for a, b in edges:
        outgoing[a].append(b)
        targets.add(b)
    active, done, back = set(), set(), set()
    order = []

    def visit(a):
        active.add(a)
        for b in outgoing[a]:
            if b in active:
                back.add((a, b))
            elif b not in done:
                visit(b)
        active.remove(a)
        done.add(a)
        order.append(a)

    connected = targets | outgoing.keys()
    for a in sorted(connected, key=lambda n: (n in targets, n)):
        if a not in done:
            visit(a)
    parents, children = defaultdict(list), defaultdict(list)
    for a, b in edges:
        if (a, b) in back:
            a, b = b, a
        parents[b].append(a)
        children[a].append(b)
    levels, columns = {}, defaultdict(list)
    for a in reversed(order):
        levels[a] = max((levels[p] + 1 for p in parents[a]), default=0)
        columns[levels[a]].append(a)
    xy = {}

    def arrange(i, neighbors):
        def center(a):
            adjacent = neighbors.get(a)
            if adjacent:
                return sum(xy[b][1] for b in adjacent) / len(adjacent)
            return xy.get(a, (0, 0))[1]

        column = columns[i]
        column.sort(key=lambda a: (center(a), a))
        for j, a in enumerate(column):
            xy[a] = (56 * i, 40 * j - 20 * (len(column) - 1))

    for i in sorted(columns):
        arrange(i, {})
    for neighbors in (parents, children) * 2:
        for i in sorted(columns, reverse=neighbors is children):
            arrange(i, neighbors)
    corridors = {}
    width = 56 * (len(columns) - 1) + 84
    height = 54 + 2 * max((abs(y) for x, y in xy.values()), default=0)
    if len(columns) > 10 and width > 3.2 * height:
        bands = 3 if len(columns) > 24 else 2
        per_band = math.ceil(len(columns) / bands)
        band = {a: level // per_band for a, level in levels.items()}
        crossing = defaultdict(list)
        for a, b in edges:
            if band[a] < band[b]:
                crossing[band[a]].append((a, b))

        # Leave room for every stream between bands, even on a branched graph.
        # Spread sparse chains vertically to fill the preview frame.
        band_width = 56 * (per_band - 1) + 84
        pitch = math.ceil((band_width / 2.6 - 54) / (bands - 1))
        top = 0
        for i in range(bands):
            members = [a for a in xy if band[a] == i]
            radius = max(abs(xy[a][1]) for a in members)
            for a in members:
                xy[a] = (56 * (levels[a] % per_band), top + radius + xy[a][1])
            bottom = top + 2 * radius
            channels = crossing[i]
            span = 8 * (len(channels) - 1)
            top = max(top + pitch, bottom + 86, bottom + 48 + span)
            for j, edge in enumerate(channels):
                corridors[edge] = (bottom + top - span) // 2 + 8 * j

    bottom = max((y for x, y in xy.values()), default=-48)
    for j, a in enumerate(sorted(nodes.keys() - connected)):
        xy[a] = (80 * (j % 4), bottom + 48 + 44 * (j // 4))
    return xy, corridors, back


def _canvas(nodes, positions):
    if not isinstance(positions, dict) or not nodes:
        return None
    points = {}
    for a in nodes:
        point = positions.get(a)
        if not isinstance(point, dict) or not all(
            type(point.get(k)) in (int, float) and math.isfinite(point[k])
            for k in ("x", "y")
        ):
            return None
        points[a] = point["x"], point["y"]
    # A uniform scale leaves at least one row or column of separation.
    gap = min(
        (
            max(abs(x - u) / 56, abs(y - v) / 40)
            for (x, y), (u, v) in combinations(points.values(), 2)
        ),
        default=1,
    )
    if not gap:
        return None
    x0, y0 = next(iter(points.values()))
    return {
        a: (round((x - x0) / gap), round((y - y0) / gap))
        for a, (x, y) in points.items()
    }


def render(topology, positions=None):
    nodes, edges = graph(topology)
    xy = _canvas(nodes, positions)
    corridors = {}
    back = set()
    if xy is None:
        xy, corridors, back = _layered(nodes, edges)
    shapes = {a: _symbol(kind) for a, kind in nodes.items()}
    drawing, streams, arrows = [], [], []
    bounds = []
    sources = {a for a, b in edges}
    targets = {b for a, b in edges}

    def stream(*points):
        bounds.extend(points)
        streams.append("M" + " L".join(f"{x} {y}" for x, y in points))
        x, y = points[-1]
        arrows.append(f"M{x} {y}l-5 -3v6Z")

    for a in nodes:
        x, y = xy[a]
        w, symbol = shapes[a]
        drawing.append(f'<g transform="translate({x} {y})">{symbol}</g>')
        bounds.extend([(x - w, y - 15), (x + w, y + 15)])
        ports = topology["units"].get(a, {}).get("ports", [])
        if a not in targets and (
            not ports or any("inlet" in p.lower() or "feed" in p.lower() for p in ports)
        ):
            stream((x - w - 18, y), (x - w, y))
        if a not in sources:
            stream((x + w, y), (x + w + 18, y))

    lane = max((y for x, y in xy.values()), default=0) + 24
    for a, b in edges:
        x, y = xy[a]
        u, v = xy[b]
        start, end = (x + shapes[a][0], y), (u - shapes[b][0], v)
        if (a, b) in corridors:
            channel = corridors[a, b]
        elif (a, b) in back or u - x < 48:
            channel = lane
            lane += 9
        elif u - x <= 56:
            stream(start, (x + 28, y), (x + 28, v), end)
            continue
        else:
            # Prefer a channel near the endpoints that clears intervening units.
            rows = [r for c, r in xy.values() if x < c < u]
            mid = (y + v) // 2
            channel = min(
                [mid] + [r + d for r in rows for d in (-20, 20)],
                key=lambda h: (sum(abs(h - r) < 18 for r in rows), abs(h - mid), h),
            )
        stream(
            start, (x + 26, y), (x + 26, channel), (u - 26, channel), (u - 26, v), end
        )

    def extent(axis, minimum):
        coords = [p[axis] for p in bounds] or [0]
        lo, hi = min(coords), max(coords)
        size = max(minimum, hi - lo + 24)
        return (lo + hi - size) // 2, size

    left, width = extent(0, 240)
    top, height = extent(1, 120)
    drawing.append(f'<path d="{"".join(streams)}"/>')
    # vector-effect is not inherited by SVG geometry.
    body = "".join(drawing).replace("/>", ' vector-effect="non-scaling-stroke"/>')
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{left} {top} {width} {height}">'
        f'<g fill="none" stroke="#18181b" stroke-width="1.5">{body}</g>'
        f'<path fill="#18181b" stroke="none" d="{"".join(arrows)}"/></svg>'
    )
    if len(svg) > 24000:
        raise ValueError("Preview exceeds 24 KB")
    return svg


def write(root: Path, topology: dict, positions: dict | None = None) -> Path:
    from idaes_studio.workspace import atomic_write_text

    path = root / "preview.svg"
    atomic_write_text(path, render(topology, positions))
    return path
