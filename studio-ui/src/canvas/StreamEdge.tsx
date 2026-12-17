import {
  formatStreamName,
  formatUnitName,
  measurement,
  label,
  qualified,
} from "../utils/engineeringFormat";
import { endpoint } from "./graph";
import { useId, useRef } from "react";
import {
  BaseEdge,
  EdgeLabelRenderer,
  getSmoothStepPath,
  type ConnectionLineComponentProps,
  type Edge,
  type EdgeProps,
  useReactFlow,
} from "@xyflow/react";
import { setStudio, useStudioStore } from "../state/studioStore";
import type { Arc } from "./graph";
import type { Point } from "./layoutEngine";
export type StreamFlowEdge = Edge<
  Arc & {
    inspect?: (x: number, y: number) => void;
    route?: Point[];
    move?: (points: Point[], save: boolean) => void;
  },
  "stream"
>;

export function ConnectionPreview(p: ConnectionLineComponentProps) {
  const id = useId();
  const reverse = p.fromHandle.type === "target";
  const [path] = getSmoothStepPath({
    sourceX: p.fromX,
    sourceY: p.fromY,
    targetX: p.toX,
    targetY: p.toY,
    sourcePosition: p.fromPosition,
    targetPosition: p.toPosition,
    borderRadius: 0,
  });
  const marker = "url(#" + id + ")";
  return (
    <g
      color={
        p.connectionStatus === "invalid" ? "var(--danger)" : "var(--accent)"
      }
    >
      <defs>
        <marker
          id={id}
          orient="auto-start-reverse"
          markerWidth="6"
          markerHeight="6"
          refX="6"
          refY="3"
        >
          <path fill="currentColor" d="M0 0L6 3L0 6Z" />
        </marker>
      </defs>
      <path
        d={path}
        stroke="currentColor"
        strokeWidth="2"
        fill="none"
        markerStart={reverse ? marker : undefined}
        markerEnd={reverse ? undefined : marker}
      />
    </g>
  );
}

// Keep the end nozzles fixed even when dragging a completely straight run.
export function shiftSegment(points: Point[], i: number, delta: number) {
  const a = points[i],
    b = points[i + 1],
    horizontal = a.y === b.y;
  const axis = horizontal ? "y" : "x",
    along = horizontal ? "x" : "y";
  const step =
    Math.sign(b[along] - a[along]) *
    Math.min(24, Math.abs(b[along] - a[along]) / 4);
  const start = i === 0 ? { ...a, [along]: a[along] + step } : a;
  const end = i === points.length - 2 ? { ...b, [along]: b[along] - step } : b;
  return [
    ...points.slice(0, i),
    ...(start !== a ? [a, start] : []),
    { ...start, [axis]: start[axis] + delta },
    { ...end, [axis]: end[axis] + delta },
    ...(end !== b ? [end, b] : []),
    ...points.slice(i + 2),
  ];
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

function fallback(props: EdgeProps<StreamFlowEdge>) {
  // With zero corner radius the quadratic controls coincide with the bends.
  const [path] = getSmoothStepPath({ ...props, borderRadius: 0 });
  const numbers = path.match(/-?\d+(?:\.\d+)?(?:e[+-]?\d+)?/gi)!.map(Number);
  const points: Point[] = [];
  for (let i = 0; i < numbers.length; i += 2) {
    const x = numbers[i],
      y = numbers[i + 1],
      last = points.at(-1);
    if (last?.x !== x || last.y !== y) points.push({ x, y });
  }
  return points;
}

export function StreamEdge(props: EdgeProps<StreamFlowEdge>) {
  const { data, selected, markerEnd } = props;
  const system = useStudioStore((s) => s.unitSystem);
  const { screenToFlowPosition } = useReactFlow();
  const drag = useRef<{ points: Point[]; index: number; origin: Point } | null>(
    null,
  );
  let points = data?.route ?? fallback(props);
  if (points.length < 2) return null;
  if (points.length > 2) {
    points = anchorRoute(points, true, { x: props.sourceX, y: props.sourceY });
    points = anchorRoute(points, false, { x: props.targetX, y: props.targetY });
  }
  const path = "M" + points.map((p) => p.x + "," + p.y).join(" L");
  const segments = points.slice(1).map((b, i) => {
    const a = points[i];
    return {
      i,
      x: (a.x + b.x) / 2,
      y: (a.y + b.y) / 2,
      horizontal: a.y === b.y,
      length: Math.hypot(a.x - b.x, a.y - b.y),
    };
  });
  const best = segments.reduce((a, b) => (a.length >= b.length ? a : b));
  const { uc = [], oc = [] } = data?.overlay ?? {};
  const stream = data?.stream;
  const readout = Object.entries(stream?.values ?? {})
    .filter(([k]) => /flow|temp|press|^[FTP]$/i.test(k))
    .map(
      ([k, v]) => label(k) + " " + measurement(v, stream?.units?.[k], system),
    )
    .join(" · ");
  function move(e: React.PointerEvent, save: boolean) {
    if (!drag.current) return;
    const { points, index, origin } = drag.current;
    const axis = points[index].y === points[index + 1].y ? "y" : "x";
    const delta =
      screenToFlowPosition({ x: e.clientX, y: e.clientY })[axis] - origin[axis];
    data?.move?.(
      delta ? shiftSegment(points, index, delta) : points,
      save && !!delta,
    );
    if (save) drag.current = null;
  }
  return (
    <>
      <BaseEdge
        path={path}
        markerEnd={markerEnd}
        style={{
          stroke: selected || data?.recycle ? "var(--accent)" : "var(--pipe)",
          strokeWidth: selected ? 2.4 : 1.8,
          strokeDasharray: data?.recycle ? "7 5" : undefined,
        }}
      />
      {!!oc.length && <path className="stream-highlight oc" d={path} />}
      {!!uc.length && <path className="stream-highlight uc" d={path} />}
      {data?.move && (
        <g
          className="grips"
          onPointerMove={(e) => move(e, false)}
          onPointerUp={(e) => move(e, true)}
          onPointerCancel={() => {
            if (drag.current) data.move?.(drag.current.points, false);
            drag.current = null;
          }}
        >
          {[points[0], points.at(-1)!].map((p, i) => {
            const near = i ? points.at(-2)! : points[1];
            return (
              <circle
                key={i}
                cx={p.x + Math.sign(near.x - p.x) * 15}
                cy={p.y + Math.sign(near.y - p.y) * 15}
                r={4}
              />
            );
          })}
          {segments
            .filter((s) => s.length > 36)
            .map((s) => (
              <rect
                key={s.i}
                className="bend nodrag nopan"
                x={s.x - 5}
                y={s.y - 5}
                width="10"
                height="10"
                rx="2"
                style={{ cursor: s.horizontal ? "ns-resize" : "ew-resize" }}
                onPointerDown={(e) => {
                  e.stopPropagation();
                  e.currentTarget.parentElement!.setPointerCapture(e.pointerId);
                  drag.current = {
                    points,
                    index: s.i,
                    origin: screenToFlowPosition({
                      x: e.clientX,
                      y: e.clientY,
                    }),
                  };
                  setStudio({ selectedArcId: props.id, selectedUnitId: null });
                }}
              />
            ))}
        </g>
      )}
      <EdgeLabelRenderer>
        <button
          onDoubleClick={(event) => {
            event.stopPropagation();
            data?.inspect?.(event.clientX, event.clientY);
          }}
          onClick={() =>
            setStudio({
              selectedArcId: props.id,
              selectedUnitId: null,
              activeRightTab: "Inlet / Outlet Streams",
            })
          }
          className={"stream nodrag nopan" + (selected ? " selected" : "")}
          style={{
            transform: `translate(-50%,-50%) translate(${best.x + (best.horizontal ? 0 : 22 + (uc.length ? 11 : 0) + (oc.length ? 11 : 0))}px,${best.y - (best.horizontal ? 17 : 0)}px)`,
          }}
          title={[
            formatStreamName(props.id),
            data?.source &&
              data.destination &&
              formatUnitName(endpoint(data.source)[0]) +
                " → " +
                formatUnitName(endpoint(data.destination)[0]),
            readout,
          ]
            .filter(Boolean)
            .join(" · ")}
        >
          {formatStreamName(props.id)}
          {!!uc.length && (
            <small className="uc" title={uc.map(qualified).join("\n")}>
              Under
            </small>
          )}
          {!!oc.length && (
            <small className="oc" title={oc.map(qualified).join("\n")}>
              Over
            </small>
          )}
          {readout && <span>{readout}</span>}
        </button>
      </EdgeLabelRenderer>
    </>
  );
}
