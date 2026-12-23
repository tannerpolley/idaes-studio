import { describe, expect, it } from "vitest";
import type { Point } from "../../canvas/computeLayout";
import { graphOf } from "../../canvas/graph";
import {
  anchorRoute,
  conflicts,
  dutyBox,
  dutyLine,
  placeLabel,
  placeLabels,
  routeAll,
  unitBoxes,
} from "../../canvas/routing";

const ports: Record<string, string[]> = {
  T_FEED: ["outlet"],
  M101: ["toluene_feed", "H_FEED", "recycle", "recovered", "outlet"],
  H101: ["inlet", "outlet"],
  R101: ["inlet", "outlet"],
  F101: ["inlet", "vap_outlet", "liq_outlet"],
  S101: ["inlet", "purge", "recycle"],
  C101: ["inlet", "outlet"],
  MEM101: ["inlet", "retentate", "permeate"],
  C102: ["inlet", "outlet"],
  FUEL: ["inlet"],
  F102: ["inlet", "vap_outlet", "liq_outlet"],
  BENZ: ["inlet"],
  TOL_BOT: ["inlet"],
};
const arcs = [
  "T_FEED.outlet M101.toluene_feed",
  "M101.outlet H101.inlet",
  "H101.outlet R101.inlet",
  "R101.outlet F101.inlet",
  "F101.vap_outlet S101.inlet",
  "S101.recycle C101.inlet",
  "C101.outlet M101.recycle",
  "S101.purge MEM101.inlet",
  "MEM101.permeate C102.inlet",
  "C102.outlet M101.recovered",
  "MEM101.retentate FUEL.inlet",
  "F102.vap_outlet BENZ.inlet",
  "F102.liq_outlet TOL_BOT.inlet",
].map((ends, i) => {
  const [source, destination] = ends.split(" ");
  return { name: "a" + String(i + 1).padStart(2, "0"), source, destination };
});
const { units } = graphOf({
  rev: 1,
  state_seq: 1,
  dof: 0,
  struct_hash: "x",
  topology: {
    units: Object.fromEntries(
      Object.entries(ports).map(([name, ports]) => [name, { ports }]),
    ),
    arcs,
  },
});
const links = [
  ...arcs,
  { name: "transfer", source: "F101.liq_outlet", destination: "F102.inlet" },
];
const former: Record<string, Point> = {
  T_FEED: { x: 0, y: 360 },
  M101: { x: 200, y: 360 },
  H101: { x: 400, y: 360 },
  R101: { x: 600, y: 360 },
  F101: { x: 800, y: 360 },
  S101: { x: 1000, y: 200 },
  C101: { x: 600, y: 160 },
  MEM101: { x: 1200, y: 200 },
  C102: { x: 400, y: 0 },
  FUEL: { x: 1400, y: 200 },
  F102: { x: 1000, y: 520 },
  BENZ: { x: 1200, y: 420 },
  TOL_BOT: { x: 1200, y: 620 },
};
const current = {
  ...former,
  C102: { x: 400, y: 40 },
  F102: { x: 1040, y: 520 },
  BENZ: { x: 1240, y: 420 },
  TOL_BOT: { x: 1240, y: 620 },
};
const duties = [
  ["H101", "heat", 84],
  ["F101", "heat", 134],
  ["MEM101", "heat", 84],
  ["F102", "heat", 134],
  ["C101", "work", -58],
  ["C102", "work", -58],
] as const;
function scene(at: Record<string, Point>) {
  const labels = duties.map(([unit, kind, drop]) => ({
    kind,
    unit: at[unit],
    at: { x: at[unit].x, y: at[unit].y + drop },
  }));
  return {
    units,
    links,
    at,
    boxes: [
      ...units.flatMap((u) => unitBoxes(u, at[u.name])),
      ...labels.map((d) => dutyBox(d.kind, d.at)),
    ],
    duties: labels.map((d) => dutyLine(d.kind, d.at, d.unit)),
  };
}

describe.each([
  ["current", current],
  ["former", former],
])("the %s HDA positions", (_, at) => {
  const input = scene(at);
  const hits = (routes: Record<string, Point[]>) =>
    Object.entries(routes).flatMap(([name, route]) =>
      conflicts(route, input.boxes, []).hits ? [name] : [],
    );
  it("need routing around equipment and get it on every stream", () => {
    const plain = routeAll({ ...input, search: false });
    expect(hits(plain)).toEqual(expect.arrayContaining(["a07", "a10"]));
    const routes = routeAll(input);
    expect(Object.keys(routes).sort()).toEqual(links.map((l) => l.name).sort());
    expect(hits(routes)).toEqual([]);
    for (const [name, route] of Object.entries(routes)) {
      expect(route[0], name).toEqual(plain[name][0]);
      expect(route.at(-1), name).toEqual(plain[name].at(-1));
      for (const [i, p] of route.slice(1).entries())
        expect(p.x === route[i].x || p.y === route[i].y, name).toBe(true);
    }
  });
  it("leaves room for every stream number", () => {
    const routes = Object.values(routeAll(input));
    const lines = [...routes, ...input.duties];
    for (const route of routes) {
      const { box } = placeLabel(route, 30, { boxes: input.boxes, lines });
      expect(lines.some((l) => conflicts(l, [box], []).hits)).toBe(false);
    }
  });
});

it("keeps clear automatic routes and every manual route as they are", () => {
  const input = scene(current);
  const plain = routeAll({ ...input, search: false });
  // A legal detour nobody would find by default, and one through a caption.
  const clear = [
    { x: 316, y: 416 },
    { x: 340, y: 416 },
    { x: 340, y: 410 },
    { x: 380, y: 410 },
    { x: 380, y: 416 },
    { x: 400, y: 416 },
  ];
  const routes = routeAll({
    ...input,
    preferred: { a02: clear },
    manual: { a10: plain.a10 },
  });
  expect(routes.a02).toBe(clear);
  expect(conflicts(plain.a10, input.boxes, []).hits).toBeGreaterThan(0);
  expect(routes.a10).toEqual(plain.a10);
});
it("moves only the end of a manual route with its unit", () => {
  const input = scene({ ...current, FUEL: { x: 1400, y: 260 } });
  const manual = routeAll({ ...scene(current), search: false }).a11;
  const { a11 } = routeAll({ ...input, manual: { a11: manual } });
  expect(a11).toEqual(anchorRoute(manual, false, { x: 1400, y: 316 }));
});
it("leaves out links whose port or unit is missing", () => {
  const input = scene(current);
  const lost = [
    { name: "port", source: "F101.nowhere", destination: "F102.inlet" },
    { name: "unit", source: "X.outlet", destination: "F102.inlet" },
  ];
  expect(routeAll({ ...input, links: lost })).toEqual({});
});

describe("stream labels", () => {
  const run = [
    { x: 0, y: 100 },
    { x: 200, y: 100 },
  ];
  it("sit above the middle, or below when something is there", () => {
    expect(placeLabel(run, 40)).toMatchObject({
      x: 100,
      y: 100,
      dx: 0,
      dy: -1,
    });
    const boxes = [{ l: 0, t: 60, r: 200, b: 98 }];
    expect(placeLabel(run, 40, { boxes })).toMatchObject({ x: 100, dy: 1 });
  });
  it("still go somewhere on a stream too short for them", () => {
    for (const end of [0, 8])
      expect(
        placeLabel([
          { x: 0, y: 0 },
          { x: end, y: 0 },
        ]),
      ).toMatchObject({ x: end / 2, y: 0 });
    expect(placeLabel([{ x: 12, y: 34 }], 40)).toMatchObject({
      x: 12,
      y: 34,
      dx: 0,
      dy: -1,
    });
  });
  it("handles coincident connected ports inside another unit box without throwing", () => {
    const graph = graphOf({
      rev: 1,
      state_seq: 1,
      dof: 0,
      struct_hash: "x",
      topology: {
        units: {
          A: { ports: ["outlet"] },
          B: { ports: ["inlet"] },
          C: { ports: ["inlet"] },
        },
        arcs: [{ name: "a01", source: "A.outlet", destination: "B.inlet" }],
      },
    });
    const at: Record<string, Point> = {
      A: { x: 100, y: 100 },
      B: { x: 216, y: 100 },
      C: { x: 160, y: 100 },
    };
    const boxes = graph.units.flatMap((u) => unitBoxes(u, at[u.name]));
    const routes = routeAll({
      links: graph.arcs,
      units: graph.units,
      at,
      boxes,
    });
    expect(routes.a01.length).toBeGreaterThanOrEqual(2);
    const places = placeLabels(routes, () => 24, {
      boxes,
      lines: Object.values(routes),
      bounds: { l: 0, t: 0, r: 500, b: 400 },
    });
    expect(Number.isFinite(places.a01.x)).toBe(true);
    expect(Number.isFinite(places.a01.y)).toBe(true);
  });
  it("slide clear of a crossing line and stay in view", () => {
    const crossing = [
      { x: 100, y: 0 },
      { x: 100, y: 300 },
    ];
    const lines = [run, crossing];
    for (const bounds of [
      { l: 0, t: 0, r: 100, b: 300 },
      { l: 100, t: 0, r: 200, b: 300 },
    ]) {
      const { box } = placeLabel(run, 40, { lines, bounds });
      expect(conflicts(crossing, [box], []).hits).toBe(0);
      expect(box.l).toBeGreaterThanOrEqual(bounds.l);
      expect(box.r).toBeLessThanOrEqual(bounds.r);
    }
  });
});
