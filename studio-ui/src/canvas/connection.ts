import type { Connection } from "@xyflow/react";
import {
  formatStreamName,
  formatUnitName,
  label,
} from "../utils/engineeringFormat";
import { endpoint, type Graph } from "./graph";

type Ends = Pick<
  Connection,
  "source" | "sourceHandle" | "target" | "targetHandle"
>;

// The server accepts self-loops, reversed ports and a second stream on a used
// port, so this is the only check. `ignoreArc` is the stream being moved.
export function connectionProblem(
  graph: Graph,
  { source, sourceHandle, target, targetHandle }: Ends,
  ignoreArc?: string | null,
): string | null {
  if (!sourceHandle || !targetHandle) return "Connect a stream to a port";
  const ends = [
    { unit: source, port: sourceHandle },
    { unit: target, port: targetHandle },
  ].map((end) => {
    const unit = graph.units.find((u) => u.name === end.unit);
    return {
      ...end,
      title: formatUnitName(end.unit, unit?.type_id),
      role: unit?.ports.find((p) => p.name === end.port)?.role,
    };
  });
  const [from, to] = ends;
  if (source === target)
    return "A stream cannot connect " + from.title + " to itself";
  if (from.role === "inlet" && to.role === "inlet")
    return "Both ports are inlets. Connect an outlet to an inlet";
  if (from.role === "outlet" && to.role === "outlet")
    return "Both ports are outlets. Connect an outlet to an inlet";
  if (from.role === "inlet" || to.role === "outlet")
    return "Streams run from an outlet to an inlet";
  for (const { unit, port, title } of ends) {
    const used = graph.arcs.find(
      (arc) =>
        arc.name !== ignoreArc &&
        [arc.source, arc.destination].some((path) => {
          const [name, handle] = endpoint(path);
          return name === unit && handle === port;
        }),
    );
    if (used)
      return (
        title +
        " " +
        label(port) +
        " is already connected to " +
        formatStreamName(used.name)
      );
  }
  return null;
}
