import { useRef, useState } from "react";
import { endpoint } from "../../canvas/graph";
import { focusStream, focusUnit } from "../../state/navigation";
import {
  activeRestoredSnapshot,
  isUnverified,
  useStudioStore,
  visibleProjection,
  showError,
} from "../../state/studioStore";
import {
  formatStreamName,
  label,
  qualified,
} from "../../utils/engineeringFormat";
import { activeProcessSpecs, valueSystem } from "../../utils/specs";
import { solveReason, solveSummary } from "../../utils/solve";
import { formatQuantity } from "../../utils/unitSystem";
import { ResultsNotice } from "./ResultsNotice";
import { duties, resultsNote } from "./StreamTable";
import "./workspace.css";

/** The report as text, without the buttons that only make sense on screen. */
function reportText(report: HTMLElement) {
  const copy = report.cloneNode(true) as HTMLElement;
  copy.querySelectorAll("[data-no-copy]").forEach((el) => el.remove());
  // Line breaks and table columns only appear in the text of a rendered node.
  copy.style.cssText = "position: absolute; left: -99999px";
  report.after(copy);
  try {
    return copy.innerText || copy.textContent || "";
  } finally {
    copy.remove();
  }
}

export default function SummaryReport() {
  const s = useStudioStore(),
    model = visibleProjection(s);
  const report = useRef<HTMLDivElement>(null);
  const [copied, setCopied] = useState(false);
  const units = new Set(s.manifest?.units?.map((u) => u.name));
  const note = resultsNote(s),
    lastSolve = s.paretoPreviewSnapshot ? null : s.lastSolve;
  const energy = duties(s),
    iteration =
      !s.paretoPreviewSnapshot && s.activeJob ? s.iterations.at(-1) : null;
  const specs = activeProcessSpecs(model, s.manifest);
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
              await navigator.clipboard.writeText(reportText(report.current!));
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
        {lastSolve && (
          <p>
            <strong>Last solve</strong> {solveSummary(lastSolve)}
          </p>
        )}
        <ResultsNotice />
        <h3>Mass and Energy Overview</h3>
        {boundary.length ? (
          <table data-outdated={!!note}>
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
                  <th>
                    <button
                      className="sheet-link"
                      title="Show on flowsheet"
                      onClick={() => focusStream(st.name.replace(/^fs\./, ""))}
                    >
                      {formatStreamName(st.name)}
                    </button>
                  </th>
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
          <table data-outdated={!!note}>
            <tbody>
              {energy.map((d) => (
                <tr key={d.id}>
                  <th>
                    <button
                      className="sheet-link"
                      title="Show equipment"
                      onClick={() => focusUnit(d.unit)}
                    >
                      {d.equipment}
                    </button>
                  </th>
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
              {specs.map((v) => {
                const unit = v.name.match(/^fs\.([^.[]+)/)?.[1];
                return (
                  <tr key={v.name}>
                    <th>
                      {unit && units.has(unit) ? (
                        <button
                          className="sheet-link"
                          title="Show equipment"
                          onClick={() => focusUnit(unit)}
                        >
                          {qualified(v.name)}
                        </button>
                      ) : (
                        qualified(v.name)
                      )}
                    </th>
                    <td>
                      {formatQuantity(
                        v.value,
                        v.units,
                        valueSystem(
                          v.name,
                          v.units,
                          s.unitSystem,
                          s.manifest,
                          model,
                        ),
                      )}
                    </td>
                  </tr>
                );
              })}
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
                : isUnverified(s)
                  ? activeRestoredSnapshot(s)
                    ? "Not solved (snapshot restored)"
                    : "Not solved (unverified)"
                  : "Idle"}
        </p>
        {lastSolve?.message && <p>{lastSolve.message}</p>}
        {lastSolve && solveReason(lastSolve) && <p>{solveReason(lastSolve)}</p>}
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
