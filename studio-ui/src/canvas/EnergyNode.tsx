import { Handle, Position, type Node, type NodeProps } from "@xyflow/react";
import type { EnergyStreamInfo } from "../api/contracts";
import { useStudioStore, visibleProjection } from "../state/studioStore";
import { formatQuantity } from "../utils/unitSystem";
export type EnergyFlowNode = Node<
  EnergyStreamInfo & Record<string, unknown>,
  "energy"
>;
export function EnergyNode({ data: e }: NodeProps<EnergyFlowNode>) {
  const v = useStudioStore((s) =>
    visibleProjection(s)?.variables?.find((v) => v.name === e.variable),
  );
  const system = useStudioStore((s) => s.unitSystem);
  const heat = e.kind === "heat";
  return (
    <div className="energy-stream">
      <Handle
        type="source"
        id="power"
        position={Position.Left}
        isConnectable={false}
        className="power-anchor"
      />
      <svg width="30" height="20" viewBox="0 0 30 20" aria-hidden>
        <path
          d={heat ? "M1 10H23" : "M1 7H21V13H1Z"}
          stroke="currentColor"
          fill="none"
          strokeWidth="2"
        />
        <path d="M20 2L30 10L20 18Z" fill="currentColor" />
      </svg>
      <b>
        {heat ? "Q" : "W"} {formatQuantity(v?.value, v?.units ?? "W", system)}
      </b>
    </div>
  );
}
