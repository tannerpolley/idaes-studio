import {
  useInternalNode,
  useViewportStore,
  type Edge,
  type EdgeProps,
} from "@xyflow/react";
import type { EnergyFlowNode } from "./EnergyNode";
import { heatDrop } from "./LabelScale";
export type EnergyFlowEdge = Edge<{ reverse: boolean }, "energy">;
export function EnergyEdge({
  source,
  sourceX: x,
  sourceY,
  targetX: u,
  targetY: v,
  data,
}: EdgeProps<EnergyFlowEdge>) {
  const drop = useViewportStore((s) => heatDrop(s.transform[2]));
  const node = useInternalNode<EnergyFlowNode>(source);
  // The label moves with zoom but React Flow measures its handle only once.
  const y =
    node?.data.kind === "heat"
      ? node.internals.positionAbsolute.y + drop
      : sourceY;
  const mid = Math.min(x, u) - 34;
  const reversed = data?.reverse;
  return (
    <g className="energy-edge">
      <path
        d={`M${x} ${y}H${mid}V${v}H${u}`}
        stroke="currentColor"
        strokeDasharray="2 3"
        fill="none"
        strokeWidth={1.6}
      />
      <path
        d="M0 0L-10 -5V5Z"
        fill="currentColor"
        transform={`translate(${reversed ? x : u} ${reversed ? y : v})`}
      />
    </g>
  );
}
