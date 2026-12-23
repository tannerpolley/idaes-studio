import { useState } from "react";
import type { DiagnosticsReport, ModelProjection } from "../api/contracts";
import { api } from "../api/http";
import { graphOf, type Arc, type Unit } from "../canvas/graph";
import { focusStream, focusUnit, openRef } from "../state/navigation";
import {
  isEmptyFlowsheet,
  setStudio,
  showError,
  useStudioStore,
} from "../state/studioStore";
import { catalogName } from "../utils/catalogNames";
import {
  formatStreamName,
  formatUnitName,
  label,
  message,
  qualified,
} from "../utils/engineeringFormat";
import { fixedLimitWarnings } from "../utils/limitWarnings";
import { AdvisorIssueList } from "./recovery/AdvisorIssueList";
import { RecoverySection } from "./recovery/RecoveryWizard";
import { useRecovery } from "./recovery/useRecovery";
import "./diagnostics.css";

const partitions = {
  underconstrained: "Underspecified Equipment",
  overconstrained: "Overspecified Equipment",
  square: "Square",
  well_constrained: "Well constrained",
} as const;

const EQUATION_HINT =
  /(?:_balance|balances|_eq|eq_|constraint|equilibrium|transport|rule|relation|definition)(?:\[|$)/i;

function dofGuidance(
  dof: number | null | undefined,
  empty: boolean,
  hasDmImbalance: boolean,
  limitWarningCount: number,
): string | null {
  if (empty) {
    return "Empty flowsheet — add equipment and specifications to run diagnostics.";
  }
  if (dof == null) return null;
  if (dof === 0) {
    if (hasDmImbalance) {
      return "Square overall, but structurally imbalanced — inspect the underspecified and overspecified blocks below.";
    }
    if (limitWarningCount > 0) {
      return limitWarningCount === 1
        ? "Model is square, but 1 fixed specification is outside its limits — adjust it before simulating."
        : `Model is square, but ${limitWarningCount} fixed specifications are outside their limits — adjust them before simulating.`;
    }
    return "Model is square — ready to simulate.";
  }
  if (dof > 0) {
    return dof === 1
      ? "1 specification missing — fix one free feed or equipment specification."
      : `${dof} specifications missing — fix ${dof} free feed or equipment specifications.`;
  }
  const extra = Math.abs(dof);
  return extra === 1
    ? "Over-specified by 1 — unfix 1 specification."
    : `Over-specified by ${extra} — unfix ${extra} specifications.`;
}

function collectDmSets(report: DiagnosticsReport | null | undefined) {
  const vars = new Set<string>();
  const eqs = new Set<string>();
  const dm = report?.dm;
  if (!dm) return { vars, eqs };
  for (const blocks of Object.values(dm)) {
    if (!Array.isArray(blocks)) continue;
    for (const block of blocks) {
      for (const v of block.variables ?? []) vars.add(v);
      for (const eq of block.equations ?? []) eqs.add(eq);
    }
  }
  return { vars, eqs };
}

function resolveUnitId(rawName: string, unitMap: Map<string, Unit>): string {
  const bare = rawName.replace(/^fs\./, "");
  if (unitMap.has(bare)) return bare;
  const firstSegment = bare.split(/[.[]/)[0];
  if (firstSegment && unitMap.has(firstSegment)) return firstSegment;
  return firstSegment || bare;
}

function ComponentRefChip({
  comp,
  unitMap,
  arcSet,
  model,
  dmVars,
  dmEqs,
}: {
  comp: string;
  unitMap: Map<string, Unit>;
  arcSet: Set<string>;
  model: ModelProjection | null;
  dmVars: Set<string>;
  dmEqs: Set<string>;
}) {
  const bare = comp.replace(/^fs\./, "");
  const unit = unitMap.get(bare);
  if (unit) {
    return (
      <button
        type="button"
        className="diag-ref"
        onClick={() => focusUnit(unit.name)}
      >
        {formatUnitName(unit.name, unit.type_id)}
      </button>
    );
  }
  if (arcSet.has(bare)) {
    return (
      <button
        type="button"
        className="diag-ref"
        onClick={() => focusStream(bare)}
      >
        {formatStreamName(bare)}
      </button>
    );
  }
  const isEq =
    dmEqs.has(comp) ||
    model?.equations?.some((e) => e.name === comp) ||
    (!dmVars.has(comp) &&
      !model?.variables?.some((v) => v.name === comp) &&
      EQUATION_HINT.test(comp));
  return (
    <button
      type="button"
      className="diag-ref"
      onClick={() =>
        openRef({ kind: isEq ? "equation" : "variable", name: comp })
      }
    >
      {qualified(comp)}
    </button>
  );
}

export default function DiagnosticsPanel() {
  const {
    paretoPreviewSnapshot: preview,
    diagnostics,
    projection,
    activeJob,
  } = useStudioStore();
  const recovery = useRecovery();
  const model = preview ?? projection;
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

  const graph = graphOf(model);
  const units: Unit[] = graph.units;
  const arcs: Arc[] = graph.arcs;
  const unitMap = new Map(units.map((u) => [u.name, u]));
  const arcSet = new Set(arcs.map((a) => a.name));
  const { vars: dmVars, eqs: dmEqs } = collectDmSets(report);
  const locked = busy || !!preview || !!activeJob;

  const empty = !report && isEmptyFlowsheet(model);
  const dof = report?.dof ?? model?.dof;
  const hasDmImbalance = Boolean(
    (report?.dm?.underconstrained?.length ?? 0) > 0 ||
      (report?.dm?.overconstrained?.length ?? 0) > 0,
  );
  const limitWarningCount = fixedLimitWarnings(report).length;
  const guidance = dofGuidance(dof, empty, hasDmImbalance, limitWarningCount);

  return (
    <div className="sp diag-panel">
      <section className="diag-header" aria-label="Degrees of Freedom Summary">
        <div className="diag-header-top">
          <h3>{dof != null ? `Degrees of Freedom ${dof}` : "Diagnostics"}</h3>
          <div className="diag-actions">
            <button type="button" disabled={locked} onClick={() => run()}>
              Run Diagnostics
            </button>
            <button
              type="button"
              disabled={locked}
              onClick={() => run(["svd", "jacobian_cond"])}
            >
              Conditioning
            </button>
            <button
              type="button"
              disabled={locked}
              onClick={() => run(["degeneracy"])}
            >
              Dependencies
            </button>
          </div>
        </div>
        {guidance && <p className="diag-guidance">{guidance}</p>}
      </section>

      {(recovery.advice || recovery.result) && (
        <section className="diag-section" aria-label="Advisor Issues">
          {recovery.result && (
            <div className="rc-line" role="status">
              <span>{recovery.result}</span>
              {recovery.undo && (
                <button
                  type="button"
                  disabled={recovery.locked}
                  onClick={recovery.undo}
                >
                  Undo
                </button>
              )}
            </div>
          )}
          {recovery.advice && (
            <AdvisorIssueList
              key={recovery.advice.generated_at}
              advice={recovery.advice}
              disabled={recovery.locked}
              apply={recovery.apply}
            />
          )}
        </section>
      )}

      {report && (
        <>
          <section className="diag-section" aria-label="Structural Blocks">
            {(Object.keys(partitions) as (keyof typeof partitions)[]).map(
              (k) => {
                const blocks = report.dm?.[k];
                const kind =
                  k === "underconstrained"
                    ? "uc"
                    : k === "overconstrained"
                      ? "oc"
                      : null;
                const matchedUnits = units.filter(
                  (u) =>
                    (kind && report.unit_overlays?.[u.name]?.[kind]?.length) ||
                    blocks?.some((b) =>
                      [...(b.variables ?? []), ...(b.equations ?? [])].some(
                        (n) => n.startsWith("fs." + u.name + "."),
                      ),
                    ),
                );
                const matchedArcs = kind
                  ? arcs.filter(
                      (a) => report.arc_overlays?.[a.name]?.[kind]?.length,
                    )
                  : [];
                const alertClass =
                  kind && (blocks?.length ?? 0) > 0 ? kind : "";
                const collapseBlocks =
                  (k === "square" || k === "well_constrained") &&
                  (blocks?.length ?? 0) > 3;
                const renderBlock = (
                  block: NonNullable<typeof blocks>[number],
                  i: number,
                ) => {
                  const vars = block.variables ?? [];
                  const eqs = block.equations ?? [];
                  return (
                    <details key={i}>
                      <summary>
                        {vars.length} variable
                        {vars.length === 1 ? "" : "s"} · {eqs.length} equation
                        {eqs.length === 1 ? "" : "s"}
                      </summary>
                      <div className="diag-ref-list">
                        {vars.map((n) => (
                          <button
                            key={`var:${n}`}
                            type="button"
                            className="diag-ref"
                            onClick={() =>
                              openRef({ kind: "variable", name: n })
                            }
                          >
                            {qualified(n)}
                          </button>
                        ))}
                        {eqs.map((n) => (
                          <button
                            key={`eq:${n}`}
                            type="button"
                            className="diag-ref"
                            onClick={() =>
                              openRef({ kind: "equation", name: n })
                            }
                          >
                            {qualified(n)}
                          </button>
                        ))}
                      </div>
                    </details>
                  );
                };
                const chips =
                  matchedUnits.length > 0 || matchedArcs.length > 0 ? (
                    <div className="diag-chips">
                      {matchedUnits.map((u) => (
                        <button
                          key={u.name}
                          type="button"
                          className="diag-ref"
                          onClick={() => focusUnit(u.name)}
                        >
                          {formatUnitName(u.name, u.type_id)}
                        </button>
                      ))}
                      {matchedArcs.map((a) => (
                        <button
                          key={a.name}
                          type="button"
                          className="diag-ref"
                          onClick={() => focusStream(a.name)}
                        >
                          {formatStreamName(a.name)}
                        </button>
                      ))}
                    </div>
                  ) : null;
                return (
                  <div
                    key={k}
                    className={"entry" + (alertClass ? " " + alertClass : "")}
                  >
                    {collapseBlocks ? (
                      <details className="diag-square-group">
                        <summary>
                          <strong>
                            {partitions[k]} · {blocks?.length ?? "—"}
                          </strong>
                        </summary>
                        <div className="diag-square-list">
                          {blocks?.map(renderBlock)}
                          {chips}
                        </div>
                      </details>
                    ) : (
                      <>
                        <strong>
                          {partitions[k]} · {blocks?.length ?? "—"}
                        </strong>
                        {blocks?.map(renderBlock)}
                        {chips}
                      </>
                    )}
                  </div>
                );
              },
            )}
          </section>

          <section
            className="diag-section"
            aria-label="Warnings and Numerical Issues"
          >
            <h3>Model Warnings</h3>
            {report.warnings?.map((w, i) => (
              <div key={i} className="diag-item">
                <strong>{label(w.code)}</strong> · {message(w.message)}
                {w.components && w.components.length > 0 && (
                  <div className="diag-ref-list">
                    {w.components.map((comp) => (
                      <ComponentRefChip
                        key={comp}
                        comp={comp}
                        unitMap={unitMap}
                        arcSet={arcSet}
                        model={model}
                        dmVars={dmVars}
                        dmEqs={dmEqs}
                      />
                    ))}
                  </div>
                )}
              </div>
            ))}
            <details>
              <summary>
                Expected Vapor-Only Notes · {report.known_benign?.length ?? 0}
              </summary>
              {report.known_benign?.map((w, i) => (
                <div key={i} className="diag-item">
                  {label(w.code)} · {message(w.message)} — {message(w.reason)}
                  {w.components && w.components.length > 0 && (
                    <div className="diag-ref-list">
                      {w.components.map((comp) => (
                        <ComponentRefChip
                          key={comp}
                          comp={comp}
                          unitMap={unitMap}
                          arcSet={arcSet}
                          model={model}
                          dmVars={dmVars}
                          dmEqs={dmEqs}
                        />
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </details>
            <h3>Custom External Models · {report.unsupported?.length ?? 0}</h3>
            {report.unsupported?.map((u) => {
              const unitId = resolveUnitId(u.name, unitMap);
              const owningUnit = unitMap.get(unitId);
              return (
                <div key={u.name} className="diag-item">
                  <button
                    type="button"
                    className="diag-ref"
                    onClick={() => focusUnit(unitId)}
                  >
                    {formatUnitName(unitId, owningUnit?.type_id ?? u.type_id)} (
                    {catalogName(u.type_id)})
                  </button>{" "}
                  · {message(u.reason)}
                </div>
              );
            })}
            {report.jacobian && (
              <p className="diag-item">
                Jacobian condition{" "}
                <span className="diag-num">
                  {report.jacobian.condition_number ?? "—"}
                </span>{" "}
                {report.jacobian.scaled && "scaled"}{" "}
                {report.jacobian.singular && "singular"}
              </p>
            )}
            {report.svd && (
              <>
                <h3>Singular Values</h3>
                <p className="diag-num">
                  {report.svd.singular_values.join(", ")}
                </p>
                {report.svd.near_singular?.map((b, i) => (
                  <div key={i} className="diag-ref-list">
                    {(b.variables ?? []).map((n) => (
                      <button
                        key={`svd-var:${n}`}
                        type="button"
                        className="diag-ref"
                        onClick={() => openRef({ kind: "variable", name: n })}
                      >
                        {qualified(n)}
                      </button>
                    ))}
                    {(b.equations ?? []).map((n) => (
                      <button
                        key={`svd-eq:${n}`}
                        type="button"
                        className="diag-ref"
                        onClick={() => openRef({ kind: "equation", name: n })}
                      >
                        {qualified(n)}
                      </button>
                    ))}
                  </div>
                ))}
              </>
            )}
            {report.degeneracy_sets && (
              <>
                <h3>
                  Dependent equations · {report.degeneracy_sets.length} sets
                </h3>
                {report.degeneracy_sets.map((d, i) => (
                  <div key={i} className="diag-ref-list">
                    {d.equations.map((n) => (
                      <button
                        key={n}
                        type="button"
                        className="diag-ref"
                        onClick={() => openRef({ kind: "equation", name: n })}
                      >
                        {qualified(n)}
                        {d.multipliers?.[n] != null && (
                          <span className="diag-ref-kind">
                            {" "}
                            {d.multipliers[n]}
                          </span>
                        )}
                      </button>
                    ))}
                  </div>
                ))}
              </>
            )}
          </section>
        </>
      )}

      <div className="diag-recovery">
        <RecoverySection recovery={recovery} showAdvice={false} />
      </div>
    </div>
  );
}
