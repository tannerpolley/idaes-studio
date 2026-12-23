import {
  displayUnit,
  label,
  measurement,
  formatStreamName,
  formatUnitName,
} from "../utils/engineeringFormat";
import { useState } from "react";
import type { StreamInfo } from "../api/contracts";
import { useStudioStore, visibleProjection } from "../state/studioStore";
import { endpoint, graphOf } from "../canvas/graph";
import { resultsNote } from "./workspace/StreamTable";
import "./workspace/workspace.css";
export default function StreamsPanel({
  terminals = false,
}: { terminals?: boolean } = {}) {
  const {
      selectedUnitId: unit,
      selectedArcId: arc,
      unitSystem,
      manifest,
    } = useStudioStore(),
    model = useStudioStore(visibleProjection),
    note = useStudioStore(resultsNote);
  const [all, toggle] = useState(false);
  const graph = graphOf(model);
  const equipment = manifest?.units ?? graph.units;
  const streams = model?.streams ?? [];
  // The model also reports every port state as a stream from the port to itself.
  const isPort = (s: StreamInfo) => s.source === s.destination;
  const connected = new Set(
    streams.flatMap((s) => (isPort(s) ? [] : [s.source, s.destination])),
  );
  const ports = new Map(
    graph.units
      .find((u) => u.name === unit)
      ?.ports.map((p) => [p.name, p.role]),
  );
  for (const p of manifest?.units?.find((u) => u.name === unit)?.ports ?? [])
    ports.set(p.name, p.direction);
  const isInlet = (s: StreamInfo) =>
    isPort(s)
      ? ports.get(endpoint(s.source)[1]) === "inlet"
      : endpoint(s.destination)[0] === unit;
  const sided = !!unit && !all;
  const rows = streams.filter((s) => {
    if (isPort(s)) {
      const [name, port] = endpoint(s.source);
      return (
        sided && name === unit && ports.has(port) && !connected.has(s.source)
      );
    }
    return (
      all ||
      (!unit &&
        !arc &&
        (!terminals ||
          equipment.some(
            (u) =>
              /(?:^|[:.])(Feed|Product)$/i.test(u.type_id) &&
              [s.source, s.destination].some((p) => endpoint(p)[0] === u.name),
          ))) ||
      (arc && s.name.replace(/^fs\./, "") === arc) ||
      (unit && [s.source, s.destination].some((p) => endpoint(p)[0] === unit))
    );
  });
  if (sided) rows.sort((a, b) => Number(isInlet(b)) - Number(isInlet(a)));
  const keys = new Set([
    "flow_mol",
    "temperature",
    "pressure",
    "vapor_frac",
    "enth_mol",
    ...rows.flatMap((r) => Object.keys(r.values ?? {})),
  ]);
  return (
    <div className="sp streams">
      {(unit || arc) && (
        <button onClick={() => toggle(!all)}>
          {all ? "Show selection" : "Show all streams"}
        </button>
      )}
      {note && (
        <p className="results-note" role="status">
          {note}
        </p>
      )}
      {rows.length ? (
        <div className="scroll">
          <table
            data-outdated={!!note}
            style={{ minWidth: 108 + rows.length * 74 }}
          >
            <thead>
              <tr>
                <th>Property</th>
                {rows.map((r) => (
                  <th
                    title={
                      isPort(r)
                        ? undefined
                        : formatUnitName(endpoint(r.source)[0]) +
                          " → " +
                          formatUnitName(endpoint(r.destination)[0])
                    }
                    key={r.name}
                  >
                    {isPort(r) ? label(r.source) : formatStreamName(r.name)}
                    {sided && (
                      <small>
                        {isPort(r)
                          ? "Not connected"
                          : isInlet(r)
                            ? "Inlet"
                            : "Outlet"}
                      </small>
                    )}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {[...keys].map((k) => {
                const unit = displayUnit(
                  rows.find((r) => r.units?.[k])?.units?.[k],
                  unitSystem,
                );
                return (
                  <tr key={k}>
                    <th>
                      {label(k)}
                      {unit !== "—" && <small>{unit}</small>}
                    </th>
                    {rows.map((r) => {
                      const text = measurement(
                        r.values?.[k],
                        r.units?.[k],
                        unitSystem,
                      );
                      // A stream on another basis keeps its own unit.
                      return (
                        <td key={r.name}>
                          {text.endsWith(" " + unit)
                            ? text.slice(0, -unit.length - 1)
                            : text}
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <p>No streams in this selection.</p>
      )}
    </div>
  );
}
