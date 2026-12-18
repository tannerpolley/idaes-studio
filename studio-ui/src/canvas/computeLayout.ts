import type { ElkNode } from "elkjs";
import {
  endpoint,
  height,
  width,
  offset,
  type Graph,
  type Unit,
} from "./graph";
export type Point = { x: number; y: number };
export type Layout = {
  positions: Record<string, Point>;
  routes: Record<string, Point[]>;
};
export async function computeLayout(graph: Graph): Promise<Layout> {
  const { default: ELK } = await import("elkjs/lib/elk.bundled.js");
  const units = new Map(graph.units.map((u) => [u.name, u]));
  const outgoing = new Map(graph.units.map((u) => [u, [] as Unit[]]));
  const incoming = new Set<Unit>();
  const edges = graph.arcs.flatMap((a) => {
    const [s, sp] = endpoint(a.source),
      [t, tp] = endpoint(a.destination);
    const source = units.get(s),
      target = units.get(t);
    if (!source || !target) return [];
    outgoing.get(source)!.push(target);
    incoming.add(target);
    return [
      {
        id: "arc:" + a.name,
        sources: [sp ? s + "." + sp : s],
        targets: [tp ? t + "." + tp : t],
      },
    ];
  });

  // Reverse each DFS tree separately to keep feed trains ahead of islands.
  const roots = graph.units.filter((u) => !incoming.has(u));
  const feeds = new Set(roots.filter((u) => /(^|[:.])Feed$/.test(u.type_id)));
  const seen = new Set<Unit>();
  const ordered: Unit[] = [];
  function appendTree(root: Unit) {
    const postorder: Unit[] = [];
    function visit(unit: Unit) {
      if (seen.has(unit)) return;
      seen.add(unit);
      outgoing.get(unit)!.forEach(visit);
      postorder.push(unit);
    }
    visit(root);
    ordered.push(...postorder.reverse());
  }
  feeds.forEach(appendTree);
  roots.forEach(appendTree);
  graph.units.forEach(appendTree);

  const root: ElkNode = {
    id: "root",
    layoutOptions: {
      "elk.algorithm": "layered",
      "elk.layered.cycleBreaking.strategy": "MODEL_ORDER",
      "elk.layered.considerModelOrder.strategy": "NODES_AND_EDGES",
      "elk.layered.considerModelOrder.components": "MODEL_ORDER",
      "elk.direction": "RIGHT",
      "elk.edgeRouting": "ORTHOGONAL",
      "elk.layered.spacing.nodeNodeBetweenLayers": "128",
      "elk.spacing.nodeNode": "180",
      "elk.spacing.edgeNode": "54",
      "elk.layered.spacing.edgeNodeBetweenLayers": "42",
    },
    children: ordered.map((u) => ({
      id: u.name,
      width,
      height,
      layoutOptions: {
        "elk.portConstraints": "FIXED_POS",
        ...(feeds.has(u) && {
          "elk.layered.layering.layerConstraint": "FIRST",
        }),
      },
      ports: u.ports.map((p) => {
        const f = offset(u.ports, p);
        return {
          id: u.name + "." + p.name,
          width: 0,
          height: 0,
          x: width * (p.side === "left" ? 0 : p.side === "right" ? 1 : f),
          y: height * (p.side === "top" ? 0 : p.side === "bottom" ? 1 : f),
          layoutOptions: {
            "elk.port.side": {
              left: "WEST",
              right: "EAST",
              top: "NORTH",
              bottom: "SOUTH",
            }[p.side],
          },
        };
      }),
    })),
    edges,
  };
  const result = await new ELK().layout(root);
  const positions: Layout["positions"] = {},
    routes: Layout["routes"] = {};
  for (const n of result.children ?? []) positions[n.id] = { x: n.x!, y: n.y! };
  for (const e of result.edges ?? []) {
    const section = e.sections?.[0];
    if (section)
      routes[e.id.slice(4)] = [
        section.startPoint,
        ...(section.bendPoints ?? []),
        section.endPoint,
      ];
  }
  return { positions, routes };
}
