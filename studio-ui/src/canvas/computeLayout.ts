import type { ElkNode } from "elkjs";
import { endpoint, height, width, offset, type Graph } from "./graph";
export type Point = { x: number; y: number };
export type Layout = {
  positions: Record<string, Point>;
  routes: Record<string, Point[]>;
};
export async function computeLayout(graph: Graph): Promise<Layout> {
  const { default: ELK } = await import("elkjs/lib/elk.bundled.js");
  const ids = new Set(graph.units.map((u) => u.name));
  const root: ElkNode = {
    id: "root",
    layoutOptions: {
      "elk.algorithm": "layered",
      "elk.direction": "RIGHT",
      "elk.edgeRouting": "ORTHOGONAL",
      "elk.layered.spacing.nodeNodeBetweenLayers": "128",
      "elk.spacing.nodeNode": "112",
      "elk.spacing.edgeNode": "54",
      "elk.layered.spacing.edgeNodeBetweenLayers": "42",
    },
    children: graph.units.map((u) => ({
      id: u.name,
      width,
      height,
      layoutOptions: { "elk.portConstraints": "FIXED_POS" },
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
    edges: graph.arcs.flatMap((a) => {
      const [s, sp] = endpoint(a.source),
        [t, tp] = endpoint(a.destination);
      return ids.has(s) && ids.has(t)
        ? [
            {
              id: "arc:" + a.name,
              sources: [sp ? s + "." + sp : s],
              targets: [tp ? t + "." + tp : t],
            },
          ]
        : [];
    }),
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
