import {
  BaseEdge,
  EdgeLabelRenderer,
  getSmoothStepPath,
  type Edge,
  type EdgeProps,
} from "@xyflow/react";
import { setStudio } from "../state/studioStore";
import type { Arc } from "./graph";
import type { Point } from "./layoutEngine";
export type StreamFlowEdge = Edge<Arc & { route?: Point[] }, "stream">;
export function StreamEdge(props: EdgeProps<StreamFlowEdge>) {
  const { data, selected, markerEnd } = props;
  let [path, x, y] = getSmoothStepPath({ ...props, borderRadius: 0 });
  const points = data?.route;
  if (points?.length) {
    path = "M" + points.map((p) => p.x + "," + p.y).join(" L");
    let longest = 0;
    points.slice(1).forEach((p, i) => {
      const a = points[i],
        length = Math.hypot(a.x - p.x, a.y - p.y);
      if (length > longest) {
        longest = length;
        x = (a.x + p.x) / 2;
        y = (a.y + p.y) / 2;
      }
    });
  }
  const stream = data?.stream;
  const readout = Object.entries(stream?.values ?? {})
    .filter(([k]) => /flow|temp|press|^[FTP]$/i.test(k))
    .map(
      ([k, v]) =>
        k +
        " " +
        (v == null ? "—" : Number(v.toPrecision(4))) +
        " " +
        (stream?.units?.[k] ?? ""),
    )
    .join(" · ");
  return (
    <>
      <BaseEdge
        path={path}
        markerEnd={markerEnd}
        style={{
          stroke: selected ? "var(--accent)" : "var(--pipe)",
          strokeWidth: selected ? 3 : 1.7,
          strokeDasharray: data?.recycle ? "6 4" : undefined,
        }}
      />
      <EdgeLabelRenderer>
        <button
          onClick={() =>
            setStudio({
              selectedArcId: props.id,
              selectedUnitId: null,
              activeRightTab: "Streams",
            })
          }
          className={"stream nodrag nopan" + (selected ? " selected" : "")}
          style={{
            transform:
              "translate(-50%,-50%) translate(" + x + "px," + y + "px)",
          }}
          title={readout}
        >
          {data?.name}
          {readout && <span>{readout}</span>}
        </button>
      </EdgeLabelRenderer>
    </>
  );
}
