import { EdgeLabelRenderer, type Edge, type EdgeProps } from "@xyflow/react";
import type { Point } from "./computeLayout";
import { labelTransform, placeLabel, type LabelPlace } from "./routing";
export type TransferFlowEdge = Edge<
  { title: string; route?: Point[]; labelAt?: LabelPlace },
  "transfer"
>;
const head = 10;
/** A material hand-over made in model code. Drawn, but never editable. */
export function TransferEdge({ data }: EdgeProps<TransferFlowEdge>) {
  const route = data?.route;
  if (!route || route.length < 2) return null;
  const tip = route.at(-1)!,
    bend = route.at(-2)!;
  const dx = Math.sign(tip.x - bend.x),
    dy = Math.sign(tip.y - bend.y);
  const neck = { x: tip.x - dx * head, y: tip.y - dy * head };
  const path =
    "M" + [...route.slice(0, -1), neck].map((p) => p.x + "," + p.y).join(" L");
  return (
    <>
      <g className="transfer-edge">
        <title>{data.title}</title>
        <path className="wall" d={path} />
        <path className="bore" d={path} />
        <path
          className="head"
          d={`M0 0L${-head} -5.5V5.5Z`}
          transform={`translate(${tip.x} ${tip.y}) rotate(${(Math.atan2(dy, dx) * 180) / Math.PI})`}
        />
      </g>
      <EdgeLabelRenderer>
        <span
          className="transfer-label nodrag nopan"
          title={data.title}
          style={{
            transform: labelTransform(data.labelAt ?? placeLabel(route)),
          }}
        >
          Package transfer
        </span>
      </EdgeLabelRenderer>
    </>
  );
}
