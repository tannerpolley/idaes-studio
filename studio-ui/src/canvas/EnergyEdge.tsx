import type { Edge, EdgeProps } from "@xyflow/react";
export type EnergyFlowEdge = Edge<{ reverse: boolean }, "energy">;
export function EnergyEdge({
  sourceX: x,
  sourceY: y,
  targetX: u,
  targetY: v,
  data,
}: EdgeProps<EnergyFlowEdge>) {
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
