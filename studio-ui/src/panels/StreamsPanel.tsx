import { useState } from "react";
import { useStudioStore, visibleProjection } from "../state/studioStore";
import { endpoint } from "../canvas/graph";
export default function StreamsPanel() {
  const { selectedUnitId: unit, selectedArcId: arc } = useStudioStore(),
    model = useStudioStore(visibleProjection);
  const [all, toggle] = useState(false);
  const rows = (model?.streams ?? []).filter(
    (s) =>
      all ||
      (!unit && !arc) ||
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
                  <th title={r.source + " → " + r.destination} key={r.name}>
                    {r.name}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {[...keys].map((k) => (
                <tr key={k}>
                  <th>{k}</th>
                  {rows.map((r) => (
                    <td key={r.name}>
                      {r.values?.[k]?.toPrecision(5) ?? "—"}{" "}
                      <small>{r.units?.[k]}</small>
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
