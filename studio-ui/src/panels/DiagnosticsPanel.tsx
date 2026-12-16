import {
  formatUnitName,
  message,
  qualified,
  label,
} from "../utils/engineeringFormat";
import { catalogName } from "../utils/catalogNames";
import { useState } from "react";
import { api } from "../api/http";
import { setStudio, useStudioStore, showError } from "../state/studioStore";
import { graphOf } from "../canvas/graph";
const partitions = {
  underconstrained: "Underspecified Equipment",
  overconstrained: "Overspecified Equipment",
  square: "Square",
  well_constrained: "Well constrained",
} as const;
function focus(name: string) {
  setStudio({ selectedUnitId: name, selectedArcId: null });
  const node = Array.from(
    document.querySelectorAll<HTMLElement>(".react-flow__node"),
  ).find((n) => n.dataset.id === name);
  node?.focus();
}
export default function DiagnosticsPanel() {
  const {
    paretoPreviewSnapshot: preview,
    diagnostics,
    projection,
    activeJob,
  } = useStudioStore();
  const report = preview
    ? preview.diagnostics
    : (diagnostics ?? projection?.diagnostics);
  const [busy, wait] = useState(false);
  async function run(extra: string[] = []) {
    wait(true);
    try {
      const r = await api.diagnostics({
        checks: ["structural", "numerical", ...extra],
      });
      setStudio((s) =>
        r.rev === s.rev && r.state_seq === s.stateSeq
          ? { diagnostics: r.report }
          : s,
      );
    } catch (e) {
      showError(e);
    } finally {
      wait(false);
    }
  }
  const units = graphOf(preview ?? projection).units;
  const locked = busy || !!preview || !!activeJob;
  return (
    <div className="sp">
      <div className="line">
        <button disabled={locked} onClick={() => run()}>
          Run Diagnostics
        </button>
        <button disabled={locked} onClick={() => run(["svd", "jacobian_cond"])}>
          Conditioning
        </button>
        <button disabled={locked} onClick={() => run(["degeneracy"])}>
          Dependencies
        </button>
      </div>
      {report && (
        <>
          <h3>Degrees of Freedom {report.dof}</h3>
          {(Object.keys(partitions) as (keyof typeof partitions)[]).map((k) => {
            const blocks = report.dm?.[k],
              kind =
                k === "underconstrained"
                  ? "uc"
                  : k === "overconstrained"
                    ? "oc"
                    : null;
            return (
              <div key={k} className={"entry " + (kind ?? "")}>
                <strong>
                  {partitions[k]} · {blocks?.length ?? "—"}
                </strong>
                {blocks?.map((block, i) => {
                  const names = [
                    ...(block.variables ?? []),
                    ...(block.equations ?? []),
                  ];
                  return (
                    <details key={i}>
                      <summary>
                        {block.variables?.length ?? 0} variable
                        {block.variables?.length === 1 ? "" : "s"} ·{" "}
                        {block.equations?.length ?? 0} equation
                        {block.equations?.length === 1 ? "" : "s"}
                      </summary>
                      {names.map((n) => (
                        <div key={n}>{qualified(n)}</div>
                      ))}
                    </details>
                  );
                })}
                {units
                  .filter(
                    (u) =>
                      (kind &&
                        report.unit_overlays?.[u.name]?.[kind]?.length) ||
                      blocks?.some((b) =>
                        [...(b.variables ?? []), ...(b.equations ?? [])].some(
                          (n) => n.startsWith("fs." + u.name + "."),
                        ),
                      ),
                  )
                  .map((u) => (
                    <button key={u.name} onClick={() => focus(u.name)}>
                      {formatUnitName(u.name, u.type_id)}
                    </button>
                  ))}
              </div>
            );
          })}
          <h3>Model Warnings</h3>
          {report.warnings?.map((w, i) => (
            <p key={i}>
              <strong>{label(w.code)}</strong> · {message(w.message)}{" "}
              {w.components?.map(qualified).join(", ")}
            </p>
          ))}
          <details>
            <summary>
              Expected Vapor-Only Notes · {report.known_benign?.length ?? 0}
            </summary>
            {report.known_benign?.map((w, i) => (
              <p key={i}>
                {label(w.code)} · {message(w.message)} — {message(w.reason)}{" "}
                {w.components?.map(qualified).join(", ")}
              </p>
            ))}
          </details>
          <h3>Custom External Models · {report.unsupported?.length ?? 0}</h3>
          {report.unsupported?.map((u) => (
            <p key={u.name}>
              {formatUnitName(u.name, u.type_id)} ({catalogName(u.type_id)}) ·{" "}
              {message(u.reason)}
            </p>
          ))}
          {report.jacobian && (
            <p>
              Jacobian condition {report.jacobian.condition_number ?? "—"}{" "}
              {report.jacobian.scaled && "scaled"}{" "}
              {report.jacobian.singular && "singular"}
            </p>
          )}
          {report.svd && (
            <>
              <h3>Singular Values</h3>
              {report.svd.singular_values.join(", ")}
              {report.svd.near_singular?.map((b, i) => (
                <p key={i}>
                  {[...(b.variables ?? []), ...(b.equations ?? [])]
                    .map(qualified)
                    .join(", ")}
                </p>
              ))}
            </>
          )}
          {report.degeneracy_sets && (
            <>
              <h3>
                Dependent equations · {report.degeneracy_sets.length} sets
              </h3>
              {report.degeneracy_sets.map((d, i) => (
                <p key={i}>
                  {d.equations
                    .map((n) => qualified(n) + " " + (d.multipliers?.[n] ?? ""))
                    .join(", ")}
                </p>
              ))}
            </>
          )}
        </>
      )}
    </div>
  );
}
