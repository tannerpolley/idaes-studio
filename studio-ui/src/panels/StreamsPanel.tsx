import {
  label,
  measurement,
  formatStreamName,
  formatUnitName,
} from "../utils/engineeringFormat";
import { useState } from "react";
import { useStudioStore, visibleProjection } from "../state/studioStore";
import { endpoint, graphOf } from "../canvas/graph";
export default function StreamsPanel({
  terminals = false,
}: { terminals?: boolean } = {}) {
  const {
      selectedUnitId: unit,
      selectedArcId: arc,
      unitSystem,
      manifest,
    } = useStudioStore(),
    model = useStudioStore(visibleProjection);
  const [all, toggle] = useState(false);
  const equipment = manifest?.units ?? graphOf(model).units;
  const rows = (model?.streams ?? []).filter(
    (s) =>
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
      (unit && [s.source, s.destination].some((p) => endpoint(p)[0] === unit)),
  );
  const keys = new Set([
    "flow_mol",
    "temperature",
    "pressure",
    "vapor_frac",
    "enth_mol",
    ...rows.flatMap((r) => Object.keys(r.values ?? {})),
  ]);
  return (
    <div className="sp">
      {(unit || arc) && (
        <button onClick={() => toggle(!all)}>
          {all ? "Show selection" : "Show all streams"}
        </button>
      )}
      {rows.length ? (
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th>Property</th>
                {rows.map((r) => (
                  <th
                    title={
                      formatUnitName(endpoint(r.source)[0]) +
                      " → " +
                      formatUnitName(endpoint(r.destination)[0])
                    }
                    key={r.name}
                  >
                    {formatStreamName(r.name)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {[...keys].map((k) => (
                <tr key={k}>
                  <th>{label(k)}</th>
                  {rows.map((r) => (
                    <td key={r.name}>
                      {measurement(r.values?.[k], r.units?.[k], unitSystem)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p>No streams in this selection.</p>
      )}
    </div>
  );
}
