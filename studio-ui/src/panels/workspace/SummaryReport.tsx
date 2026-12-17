import { useRef, useState } from "react";
import { endpoint } from "../../canvas/graph";
import {
  useStudioStore,
  visibleProjection,
  showError,
} from "../../state/studioStore";
import {
  formatStreamName,
  isInternal,
  label,
  qualified,
} from "../../utils/engineeringFormat";
import { formatQuantity } from "../../utils/unitSystem";
import { duties } from "./StreamTable";
import "./workspace.css";

export default function SummaryReport() {
  const s = useStudioStore(),
    model = visibleProjection(s);
  const report = useRef<HTMLDivElement>(null);
  const [copied, setCopied] = useState(false);
  const energy = duties(s),
    iteration =
      !s.paretoPreviewSnapshot && (s.solveStatus || s.activeJob)
        ? s.iterations.at(-1)
        : null;
  const specs =
    model?.variables?.filter((v) => v.fixed && !isInternal(v.name)) ?? [];
  const streams = (model?.streams ?? []).filter(
    (st) => st.source !== st.destination,
  );
  const sources = new Set(streams.map((st) => endpoint(st.source)[0])),
    sinks = new Set(streams.map((st) => endpoint(st.destination)[0]));
  const boundary = streams.filter(
    (st) =>
      !sinks.has(endpoint(st.source)[0]) ||
      !sources.has(endpoint(st.destination)[0]),
  );
  return (
    <article className="engineering-sheet summary-report">
      <header>
        <button
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(report.current!.innerText);
              setCopied(true);
            } catch {
              showError("Could not copy the report");
            }
          }}
        >
          {copied ? "Copied" : "Copy Report"}
        </button>
        <button onClick={() => window.print()}>Print Report</button>
      </header>
      <div ref={report}>
        <h2>Summary Report</h2>
        <p>
          {model?.mode === "optimize" ? "Optimization" : "Simulation"} ·{" "}
          {streams.length} material streams · {model?.dof ?? "—"} degrees of
          freedom{s.paretoPreviewSnapshot ? " · Snapshot preview" : ""}
        </p>
        <h3>Mass and Energy Overview</h3>
        {boundary.length ? (
          <table>
            <thead>
              <tr>
                <th>Boundary stream</th>
                <th>Mass flow</th>
                <th>Molar flow</th>
                <th>Molar enthalpy</th>
              </tr>
            </thead>
            <tbody>
              {boundary.map((st) => (
                <tr key={st.name}>
                  <th>{formatStreamName(st.name)}</th>
                  {[
                    ["flow_mass", "kg/s"],
                    ["flow_mol", "mol/s"],
                    ["enth_mol", "J/mol"],
                  ].map(([key, raw]) => (
                    <td key={key}>
                      {formatQuantity(
                        st.values?.[key],
                        st.units?.[key] ?? raw,
                        s.unitSystem,
                      )}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p>No boundary streams identified.</p>
        )}
        <h3>Equipment Duties</h3>
        {energy.length ? (
          <table>
            <tbody>
              {energy.map((d) => (
                <tr key={d.id}>
                  <th>{d.equipment}</th>
                  <td>{d.kind}</td>
                  <td>{d.value}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p>No equipment duties reported.</p>
        )}
        <h3>Active Specifications</h3>
        {specs.length ? (
          <table>
            <tbody>
              {specs.map((v) => (
                <tr key={v.name}>
                  <th>{qualified(v.name)}</th>
                  <td>{formatQuantity(v.value, v.units, s.unitSystem)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p>No fixed specifications reported.</p>
        )}
        <h3>Convergence Summary</h3>
        <p>
          Solver:{" "}
          {s.paretoPreviewSnapshot
            ? "Snapshot preview"
            : s.activeJob
              ? "Running"
              : s.solveStatus
                ? label(s.solveStatus)
                : "Idle"}
        </p>
        {iteration && (
          <p>
            Iteration {iteration.iter} · Primal infeasibility{" "}
            {iteration.inf_pr.toExponential(2)} · Dual infeasibility{" "}
            {iteration.inf_du.toExponential(2)}
          </p>
        )}
      </div>
    </article>
  );
}
