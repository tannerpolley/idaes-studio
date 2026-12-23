import { getSmoothStepPath, Position } from "@xyflow/react";
import type { Point } from "./computeLayout";
import { endpoint, height, offset, width, type Unit } from "./graph";

export type Box = {
  l: number;
  t: number;
  r: number;
  b: number;
  /** Below 1, a stream label may lean over this when nothing else is free. */
  weight?: number;
};
export type Link = { name: string; source: string; destination: string };
type Shape = Pick<Unit, "name" | "ports">;
type Positions = Record<string, Point>;
type Routes = Record<string, Point[]>;
type Port = Point & { side: Unit["ports"][number]["side"] };
/** A label hangs off (x, y) towards (dx, dy), clear of the line it names. */
export type LabelPlace = Point & { dx: number; dy: number };

// Largest text drawn while captions show their values, in canvas units. Fixed
// rather than measured, so neither zooming nor a new result moves a stream.
const caption = { width: 186, height: 77 },
  badge = { width: 96, height: 26 },
  duty = { width: 167, top: 68, bottom: 141, work: 27 },
  dutyInset = 34,
  dutyDrop = { heat: 99, work: 11 },
  labelHeight = 33,
  labelGap = 5;
// Free space around an obstacle, and between two streams running side by side.
const clearance = 3,
  laneGap = 5,
  trackWidth = 9,
  sharedWidth = 6;
const stubs = [20, 29, 42, 51, 33, 39];
// In units of path length: a longer way round always beats crossing equipment.
const hitCost = 4000,
  sharedCost = 1500,
  crossingCost = 60,
  bendCost = 40;
// Lanes tried by the fallback search with one more bend at each end.
const wideLanes = { near: 6, atSource: 14, across: 40 };
// A label may cover equipment, but only to stay off another line or in view.
const placeCost = { run: 10, side: 0.1, touched: 5, covered: 40, struck: 100 },
  labelReach = 12;

const directions = {
  left: { position: Position.Left, x: -1, y: 0 },
  right: { position: Position.Right, x: 1, y: 0 },
  top: { position: Position.Top, x: 0, y: -1 },
  bottom: { position: Position.Bottom, x: 0, y: 1 },
};

export function unitBoxes({ ports }: Shape, p: Point): Box[] {
  const beside = ports.some((port) => port.side === "bottom");
  const terminal = ports.every((port) => port.role === "inlet");
  const l = beside ? p.x + 86 : p.x + (width - caption.width) / 2;
  const t = p.y + (beside ? 74 : terminal ? 92 : 109);
  const above = ports.some((port) => port.side === "top");
  const badges = beside
    ? { l: p.x + 105, b: p.y + 72 }
    : { l: above ? p.x + width : p.x + (width - badge.width) / 2, b: p.y };
  return [
    // Equipment reaches its caption: no stream slips between the two.
    {
      l: p.x + 19,
      t: p.y + 17,
      r: p.x + 97,
      b: beside ? p.y + 95 : t + 1,
      weight: 0.9,
    },
    { l, t, r: l + caption.width, b: t + caption.height },
    {
      ...badges,
      t: badges.b - badge.height,
      r: badges.l + badge.width,
      weight: 0.2,
    },
  ];
}
export function dutyBox(kind: string, p: Point): Box {
  const [top, bottom] =
    kind === "heat" ? [duty.top, duty.bottom] : [0, duty.work];
  return { l: p.x, t: p.y + top, r: p.x + duty.width, b: p.y + bottom };
}
/** Follows EnergyEdge, with a heat label at the middle of its zoom range. */
export function dutyLine(kind: string, p: Point, unit: Point): Point[] {
  const y = p.y + (kind === "heat" ? dutyDrop.heat : dutyDrop.work),
    end = { x: unit.x + dutyInset, y: unit.y + 84 },
    // The label's handle sits just outside its left edge.
    start = p.x - 3,
    x = Math.min(start, end.x) - dutyInset;
  return [{ x: start, y }, { x, y }, { x, y: end.y }, end];
}

function tidy(points: Point[]) {
  const out: Point[] = [];
  for (const p of points) {
    const a = out.at(-1),
      z = out.at(-2);
    if (a?.x === p.x && a.y === p.y) continue;
    if (
      a &&
      z &&
      ((z.x === a.x && a.x === p.x) || (z.y === a.y && a.y === p.y))
    )
      out.pop();
    out.push(p);
  }
  if (out.length === 1 && points.length >= 2) out.push(out[0]);
  return out;
}
/** Corners of a square-cornered smooth-step path. */
export function smoothStep(
  params: Omit<Parameters<typeof getSmoothStepPath>[0], "borderRadius">,
) {
  // With zero corner radius the quadratic controls coincide with the bends.
  const [path] = getSmoothStepPath({ ...params, borderRadius: 0 });
  const n = path.match(/-?\d+(?:\.\d+)?(?:e[+-]?\d+)?/gi)!.map(Number);
  return tidy(
    Array.from({ length: n.length / 2 }, (_, i) => ({
      x: n[2 * i],
      y: n[2 * i + 1],
    })),
  );
}

// Move only the terminal leg with the unit. Interior bends stay in canvas coordinates.
export function anchorRoute(points: Point[], source: boolean, point: Point) {
  const index = source ? 0 : points.length - 1;
  const next = source ? 1 : index - 1;
  const axis = points[index].x === points[next].x ? "x" : "y";
  const result = points.slice();
  result[index] = point;
  result[next] = { ...points[next], [axis]: point[axis] };
  return result;
}

function pathLength(points: Point[]) {
  let length = 0;
  for (let i = 1; i < points.length; i++)
    length +=
      Math.abs(points[i].x - points[i - 1].x) +
      Math.abs(points[i].y - points[i - 1].y);
  return length;
}

/** Counts boxes touched, runs shared with other lines, and crossings. */
export function conflicts(points: Point[], boxes: Box[], lines: Point[][]) {
  let hits = 0,
    shared = 0,
    crossed = 0;
  for (let i = 1; i < points.length; i++) {
    const a = points[i - 1],
      b = points[i];
    const l = Math.min(a.x, b.x),
      r = Math.max(a.x, b.x),
      t = Math.min(a.y, b.y),
      d = Math.max(a.y, b.y);
    for (const o of boxes)
      if (
        r > o.l - clearance &&
        l < o.r + clearance &&
        d > o.t - clearance &&
        t < o.b + clearance
      )
        hits++;
    const flat = a.y === b.y;
    for (const line of lines)
      for (let j = 1; j < line.length; j++) {
        const c = line[j - 1],
          e = line[j];
        const L = Math.min(c.x, e.x),
          R = Math.max(c.x, e.x),
          T = Math.min(c.y, e.y),
          D = Math.max(c.y, e.y);
        if ((c.y === e.y) === flat) {
          const apart = flat ? Math.abs(a.y - c.y) : Math.abs(a.x - c.x);
          const along = flat
            ? Math.min(r, R) - Math.max(l, L)
            : Math.min(d, D) - Math.max(t, T);
          if (apart < sharedWidth && along > clearance) shared++;
        } else if (r > L && l < R && d > T && t < D) crossed++;
      }
  }
  return { hits, shared, crossed };
}

function findRoute(
  base: Point[],
  s: Port,
  t: Port,
  boxes: Box[],
  lines: Point[][],
) {
  let best = base,
    cost = Infinity;
  function consider(corners: Point[]) {
    const points = tidy(corners);
    if (points.length < 2) return;
    let value = pathLength(points) + bendCost * points.length;
    if (value >= cost) return;
    value += hitCost * conflicts(points, boxes, []).hits;
    if (value >= cost) return;
    const { shared, crossed } = conflicts(points, [], lines);
    value += sharedCost * shared + crossingCost * crossed;
    if (value < cost) {
      cost = value;
      best = points;
    }
  }
  consider(base);
  // Lanes run through the ports and just outside every obstacle.
  function lanes(axis: "x" | "y") {
    const middle = (s[axis] + t[axis]) / 2;
    const [low, high] =
      axis === "x" ? (["l", "r"] as const) : (["t", "b"] as const);
    const all = boxes.flatMap((b) => [
      b[low] - laneGap,
      b[low] - laneGap - trackWidth,
      b[high] + laneGap,
      b[high] + laneGap + trackWidth,
    ]);
    return nearest([middle, s[axis], t[axis], ...all], middle);
  }
  const nearest = (values: number[], to: number) =>
    [...new Set(values)].sort((a, b) => Math.abs(a - to) - Math.abs(b - to));
  const leave = ({ x, y, side }: Port, by: number) => ({
    x: x + directions[side].x * by,
    y: y + directions[side].y * by,
  });
  const xs = lanes("x"),
    ys = lanes("y");
  for (const i of stubs)
    for (const j of stubs) {
      const a = leave(s, i),
        b = leave(t, j);
      for (const y of ys) consider([s, a, { x: a.x, y }, { x: b.x, y }, b, t]);
      for (const x of xs) consider([s, a, { x, y: a.y }, { x, y: b.y }, b, t]);
    }
  if (cost >= hitCost) {
    const around = new Set([
      ...xs.slice(0, wideLanes.near),
      ...nearest(xs, s.x).slice(0, wideLanes.atSource),
    ]);
    for (const i of stubs)
      for (const j of [stubs[0], stubs[2]]) {
        const a = leave(s, i),
          b = leave(t, j);
        for (const x of around)
          for (const y of ys.slice(0, wideLanes.across)) {
            consider([s, a, { x, y: a.y }, { x, y }, { x: b.x, y }, b, t]);
            consider([s, a, { x: a.x, y }, { x, y }, { x, y: b.y }, b, t]);
          }
      }
  }
  return best.map(({ x, y }) => ({ x, y }));
}

/**
 * Corners of every link. Manual routes and automatic routes that are already
 * clear keep their shape; only the rest go around equipment and labels.
 */
export function routeAll({
  units,
  links,
  at,
  boxes,
  manual = {},
  preferred = {},
  duties = [],
  search = true,
}: {
  units: Shape[];
  links: Link[];
  at: Positions;
  boxes: Box[];
  manual?: Routes;
  preferred?: Routes;
  duties?: Point[][];
  search?: boolean;
}) {
  function portAt(path: string): Port | undefined {
    const [id, name] = endpoint(path);
    const ports = units.find((u) => u.name === id)?.ports ?? [];
    const port = ports.find((p) => p.name === name);
    if (!port || !at[id]) return;
    const { side } = port,
      f = offset(ports, port),
      { x, y } = directions[side];
    return {
      side,
      x: at[id].x + width * (x ? (x + 1) / 2 : f),
      y: at[id].y + height * (y ? (y + 1) / 2 : f),
    };
  }
  const routes: Routes = {},
    drawn = [...duties];
  const place = (name: string, route: Point[]) =>
    drawn.push((routes[name] = route));
  const open = links.flatMap(({ name, source, destination }) => {
    const s = portAt(source),
      t = portAt(destination);
    if (!s || !t) return [];
    let base =
      manual[name] ??
      preferred[name] ??
      smoothStep({
        sourceX: s.x,
        sourceY: s.y,
        sourcePosition: directions[s.side].position,
        targetX: t.x,
        targetY: t.y,
        targetPosition: directions[t.side].position,
      });
    for (const [source, { x, y }] of [
      [true, s],
      [false, t],
    ] as const) {
      const end = base.at(source ? 0 : -1)!;
      if (base.length > 2 && (end.x !== x || end.y !== y))
        base = anchorRoute(base, source, { x, y });
    }
    if (!manual[name]) return [{ name, s, t, base }];
    place(name, base);
    return [];
  });
  const blocked = open.filter(({ name, base }) => {
    const { hits, shared } = search
      ? conflicts(base, boxes, drawn)
      : { hits: 0, shared: 0 };
    if (hits || shared) return true;
    place(name, base);
    return false;
  });
  for (const { name, base, s, t } of blocked)
    place(name, findRoute(base, s, t, boxes, drawn));
  return routes;
}

/**
 * Puts a label beside its line: the longest run first, then the spot nearest
 * the middle that covers no equipment, line or other label.
 */
export function placeLabel(
  points: Point[],
  labelWidth = 0,
  {
    boxes = [],
    lines = [],
    bounds,
  }: { boxes?: Box[]; lines?: Point[][]; bounds?: Box } = {},
): LabelPlace & { box: Box } {
  const runs = points
    .slice(1)
    .map((b, i) => ({
      a: points[i],
      b,
      flat: points[i].y === b.y,
      length: Math.abs(b.x - points[i].x) + Math.abs(b.y - points[i].y),
    }))
    .sort((p, q) => q.length - p.length);
  const corners = lines.flat();
  let best: (LabelPlace & { box: Box }) | undefined,
    cost = Infinity;
  for (const [rank, { a, b, flat, length }] of runs.entries()) {
    const size = flat ? labelWidth : labelHeight,
      reach = size / 2 + clearance + 1;
    const [from, to] = flat ? [a.x, b.x] : [a.y, b.y];
    const middle = (from + to) / 2;
    // Beyond the middle, try the spots that just clear something else.
    const centres = [
      middle,
      ...[0.25, 0.75].map((f) => from + (to - from) * f),
      ...corners.flatMap((p) => {
        const at = flat ? p.x : p.y;
        return [at - reach, at + reach];
      }),
      ...boxes.flatMap((o) =>
        flat ? [o.l - reach, o.r + reach] : [o.t - reach, o.b + reach],
      ),
    ]
      .map((centre) => ({ centre, off: Math.abs(centre - middle) }))
      .filter(({ off }) => !off || off < (length + size) / 2 - labelReach)
      .sort((p, q) => p.off - q.off);
    for (const { centre, off } of centres) {
      const base = placeCost.run * rank + off / (length + size || 1);
      if (base >= cost) break;
      for (const [index, side] of (flat ? [-1, 1] : [1, -1]).entries()) {
        const place = flat
          ? { x: centre, y: a.y, dx: 0, dy: side }
          : { x: a.x, y: centre, dx: side, dy: 0 };
        const near = (flat ? a.y : a.x) + side * labelGap;
        const far = near + side * (flat ? labelHeight : labelWidth);
        const [low, high] = [Math.min(near, far), Math.max(near, far)];
        const box = flat
          ? { l: centre - size / 2, r: centre + size / 2, t: low, b: high }
          : { l: low, r: high, t: centre - size / 2, b: centre + size / 2 };
        let covered = 0;
        for (const o of boxes) {
          const w = Math.min(o.r, box.r) - Math.max(o.l, box.l),
            h = Math.min(o.b, box.b) - Math.max(o.t, box.t);
          if (w <= 0 || h <= 0) continue;
          covered += o.weight
            ? o.weight *
              (placeCost.touched +
                (placeCost.covered * w * h) / (labelWidth * labelHeight))
            : placeCost.covered;
        }
        const struck = lines.filter(
          (line) => conflicts(line, [box], []).hits,
        ).length;
        const outside =
          bounds &&
          (box.l < bounds.l ||
            box.r > bounds.r ||
            box.t < bounds.t ||
            box.b > bounds.b);
        const value =
          base +
          placeCost.side * index +
          covered +
          placeCost.struck * (struck + (outside ? 1 : 0));
        if (value < cost) {
          cost = value;
          best = { ...place, box };
        }
      }
    }
  }
  if (best) return best;
  const p = points[0] ?? { x: 0, y: 0 };
  return {
    x: p.x,
    y: p.y,
    dx: 0,
    dy: -1,
    box: {
      l: p.x - labelWidth / 2,
      r: p.x + labelWidth / 2,
      t: p.y - labelGap - labelHeight,
      b: p.y - labelGap,
    },
  };
}
/** Labels for every route, each clear of the ones placed before it. */
export function placeLabels(
  routes: Routes,
  widthOf: (name: string) => number,
  { boxes, ...around }: { boxes: Box[]; lines: Point[][]; bounds: Box },
) {
  const taken = [...boxes],
    places: Record<string, LabelPlace> = {};
  // Short streams have the fewest places for a label, so they choose first.
  for (const [name, route] of Object.entries(routes).sort(
    ([, p], [, q]) => pathLength(p) - pathLength(q),
  )) {
    const { box, ...place } = placeLabel(route, widthOf(name), {
      ...around,
      boxes: taken,
    });
    places[name] = place;
    taken.push(box);
  }
  return places;
}
/** Keeps the label's gap at every zoom and lets a wider one grow outwards. */
export function labelTransform({ x, y, dx, dy }: LabelPlace) {
  return `translate(${(dx - 1) * 50}%,-50%) translate(${x + labelGap * dx}px,calc(${y}px + ${15 * dy}px * var(--label-scale, 1)))`;
}
