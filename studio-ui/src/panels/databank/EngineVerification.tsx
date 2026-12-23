import { useEffect, useRef, useState } from "react";
import type {
  MethodInfo,
  PropertyCheckItem,
  PropertyDiagnosticsReport,
  PropertyPackageWithProvenance,
} from "../../api/databank";
import { api } from "../../api/http";
import { useStudioStore } from "../../state/studioStore";
import { packageLabel, qualified, unitName } from "../../utils/engineeringFormat";
import { methodAvailabilityText } from "./MethodSelector";

type CheckFailureKind = "engine-missing" | "no-solution" | "error";

type CheckState =
  | { phase: "idle"; forRev: number; forStateSeq: number }
  | { phase: "loading"; forRev: number; forStateSeq: number }
  | {
      phase: "done";
      forRev: number;
      forStateSeq: number;
      checks: PropertyCheckItem[];
      warnings: { code: string; message: string }[];
    }
  | {
      phase: "error";
      forRev: number;
      forStateSeq: number;
      kind: CheckFailureKind;
      message: string;
    };

const BANNED_PATTERN =
  /\bMCP\b|\bJSON\b|\bAPI\b|\bschema\b|\bendpoint\b|\bpatch\b|\bop\b|fs\.|m\.dual|properties\[0|T_FEED|TOL_BOT|\ba0\d\b|idaes\.models|StoichiometricReactor|GenericParameterBlock|_unit\b/;

function formatCheckState(state: string): string {
  if (/\bfs\.|properties\[|control_volume/i.test(state)) {
    return qualified(state);
  }
  return state;
}

function formatCheckValue(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return "—";
  if (value === 0) return "0";
  return String(Number(value.toPrecision(7)));
}

function formatCheckUnits(units: string | null | undefined): string {
  if (!units) return "—";
  return unitName(units);
}

function normalizeStatus(status: string): "agrees" | "differs" | "undecided" | "other" {
  const s = status.trim().toLowerCase();
  if (s === "agrees" || s === "differs" || s === "undecided") return s;
  return "other";
}

function statusDisplay(status: string): string {
  switch (normalizeStatus(status)) {
    case "agrees":
      return "✓ Agrees";
    case "differs":
      return "✕ Differs";
    case "undecided":
      return "? Undecided";
    default:
      return status;
  }
}

function classifyMessage(text: string, code = ""): CheckFailureKind {
  const combined = `${code} ${text}`;
  if (
    /not installed|epcsaft-pse|engine.*missing|engine.*unavailable|no.*engine|bundled parameters|could not be loaded|method_unavailable/i.test(
      combined,
    )
  ) {
    return "engine-missing";
  }
  if (/no.*solution|not solved|unsolved|no solved|solve.*first/i.test(combined)) {
    return "no-solution";
  }
  return "error";
}

function extractErrorMessage(err: unknown): string {
  const raw = (err instanceof Error ? err.message : String(err)).trim();
  const withoutStatus = raw.replace(/^\d{3}\s+/, "").trim();
  let text = withoutStatus;
  if (withoutStatus.startsWith("{")) {
    try {
      const parsed = JSON.parse(withoutStatus) as {
        detail?: unknown;
        message?: unknown;
        error?: { message?: unknown };
      };
      if (typeof parsed.detail === "string") text = parsed.detail.trim();
      else if (typeof parsed.error?.message === "string")
        text = parsed.error.message.trim();
      else if (typeof parsed.message === "string") text = parsed.message.trim();
    } catch {
      // Keep original text if not valid JSON.
    }
  }
  if (!text || BANNED_PATTERN.test(text)) {
    return "Could not run the Engine check. Verify the flowsheet and try again.";
  }
  return text;
}

function sanitizeServerMessage(text: string): string {
  const clean = text.trim();
  if (!clean) return "";
  if (BANNED_PATTERN.test(clean)) {
    return clean.replace(/\bfs\.[\w.]+(?:\[[^\]]*\])?/g, qualified);
  }
  return clean;
}

export function EngineVerification({
  packages,
  unbuiltNames,
  epcSaftMethod,
}: {
  packages: PropertyPackageWithProvenance[];
  unbuiltNames: string[];
  epcSaftMethod?: MethodInfo;
}) {
  const rev = useStudioStore((s) => s.rev);
  const stateSeq = useStudioStore((s) => s.stateSeq);
  const activeJob = useStudioStore((s) => s.activeJob);
  const preview = useStudioStore((s) => s.paretoPreviewSnapshot);
  const storeDiagnostics = useStudioStore(
    (s) => s.diagnostics as PropertyDiagnosticsReport | null,
  );
  const [checkState, setCheckState] = useState<CheckState>({
    phase: "idle",
    forRev: rev,
    forStateSeq: stateSeq,
  });
  const reqIdRef = useRef(0);
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  if (!packages.length && !unbuiltNames.length) return null;

  const methodUnavailable =
    epcSaftMethod != null &&
    (!epcSaftMethod.available || !epcSaftMethod.selectable);
  const methodAvailability = epcSaftMethod
    ? methodAvailabilityText(
        epcSaftMethod,
        epcSaftMethod.available && epcSaftMethod.selectable,
      )
    : null;

  const isCurrent =
    checkState.forRev === rev && checkState.forStateSeq === stateSeq;
  const activeState: CheckState = isCurrent
    ? checkState
    : storeDiagnostics?.property_checks?.length
      ? {
          phase: "done",
          forRev: rev,
          forStateSeq: stateSeq,
          checks: storeDiagnostics.property_checks,
          warnings: [],
        }
      : { phase: "idle", forRev: rev, forStateSeq: stateSeq };

  const busy = activeState.phase === "loading";
  const checkDisabled =
    busy ||
    !!activeJob ||
    !!preview ||
    packages.length === 0 ||
    methodUnavailable;

  async function runCheck() {
    if (checkDisabled) return;
    const reqId = ++reqIdRef.current;
    const callRev = rev;
    const callSeq = stateSeq;
    setCheckState({ phase: "loading", forRev: callRev, forStateSeq: callSeq });
    try {
      const res = await api.diagnostics({ checks: ["property_reference"] });
      if (!mountedRef.current || reqIdRef.current !== reqId) return;
      const report = res.report as PropertyDiagnosticsReport;
      const checks = report.property_checks ?? [];
      const warnings = [
        ...(report.warnings ?? [])
          .filter(
            (w) =>
              /property_reference|epc_?saft|engine/i.test(w.code) ||
              /engine|epc.?saft|no.*solution|not solved|no solved/i.test(
                w.message,
              ),
          )
          .map((w) => ({
            code: w.code,
            message: sanitizeServerMessage(w.message),
          })),
        ...(report.unsupported ?? [])
          .filter((u) => /epc.?saft|engine/i.test(u.reason + " " + u.type_id))
          .map((u) => ({
            code: "unsupported",
            message: sanitizeServerMessage(u.reason),
          })),
      ];
      setCheckState({
        phase: "done",
        forRev: callRev,
        forStateSeq: callSeq,
        checks,
        warnings,
      });
    } catch (err) {
      if (!mountedRef.current || reqIdRef.current !== reqId) return;
      const msg = extractErrorMessage(err);
      setCheckState({
        phase: "error",
        forRev: callRev,
        forStateSeq: callSeq,
        kind: classifyMessage(msg),
        message: msg,
      });
    }
  }

  return (
    <section
      className="db-engine-section"
      aria-labelledby="db-engine-heading"
    >
      <div className="db-engine-header">
        <h3 id="db-engine-heading">ePC-SAFT Engine &amp; Parameter Sources</h3>
        <button
          type="button"
          className="db-check-btn"
          disabled={checkDisabled}
          aria-busy={busy}
          onClick={runCheck}
        >
          {busy ? "Checking against Engine…" : "Check against Engine"}
        </button>
      </div>

      {methodUnavailable && methodAvailability && (
        <div
          role="status"
          className="db-check-banner"
          data-check-banner="engine-missing"
        >
          <strong>{methodAvailability.status}</strong>
          {methodAvailability.detail ? ` · ${methodAvailability.detail}` : ""}
        </div>
      )}

      {unbuiltNames.length > 0 && (
        <p className="db-check-note" data-check-banner="unbuilt">
          <span className="db-tag" data-status="unbuilt">
            Not built
          </span>{" "}
          {unbuiltNames.map(packageLabel).join(", ")} — Engine identity and
          parameter sources are available once the package builds.
        </p>
      )}

      {packages.map((pkg) => {
        const prov = pkg.provenance;
        const sources = prov?.sources ?? [];
        return (
          <div key={pkg.name} className="db-provenance-card">
            <div className="db-provenance-head">
              <strong>{packageLabel(pkg.name)}</strong>
              {prov ? (
                <span className="db-provenance-engine">
                  <span className="db-muted">Engine:</span>{" "}
                  <span className="db-mono">{prov.engine}</span>
                </span>
              ) : (
                <span className="db-muted">
                  Engine identity not reported.
                </span>
              )}
            </div>
            {prov &&
              (sources.length ? (
                <div className="db-scroll">
                  <table
                    className="db-sources-table"
                    aria-label="Parameter sources"
                  >
                    <thead>
                      <tr>
                        <th>Parameter source</th>
                        <th>Packet</th>
                        <th>Fingerprint</th>
                      </tr>
                    </thead>
                    <tbody>
                      {sources.map((s) => (
                        <tr key={s.id + ":" + s.fingerprint}>
                          <th>{s.title}</th>
                          <td className="db-mono">{s.id}</td>
                          <td className="db-mono">{s.fingerprint}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="db-muted">No parameter sources reported.</p>
              ))}
          </div>
        );
      })}

      <div aria-live="polite" className="db-check-results">
        {activeState.phase === "loading" && (
          <p role="status" className="db-check-note">
            Checking solved states against Engine…
          </p>
        )}

        {activeState.phase === "error" && (
          <div
            role={activeState.kind === "error" ? "alert" : "status"}
            className="db-check-banner"
            data-check-banner={activeState.kind}
          >
            <strong>
              {activeState.kind === "engine-missing"
                ? "Engine unavailable"
                : activeState.kind === "no-solution"
                  ? "No solution to check"
                  : "Check failed"}
            </strong>{" "}
            · {activeState.message}
          </div>
        )}

        {activeState.phase === "done" &&
          (activeState.checks.length > 0 ? (
            <>
              <p className="db-check-summary">
                {(() => {
                  const agrees = activeState.checks.filter(
                    (c) => normalizeStatus(c.status) === "agrees",
                  ).length;
                  const differs = activeState.checks.filter(
                    (c) => normalizeStatus(c.status) === "differs",
                  ).length;
                  const undecided = activeState.checks.filter(
                    (c) => normalizeStatus(c.status) === "undecided",
                  ).length;
                  const parts = [
                    `${activeState.checks.length} ${activeState.checks.length === 1 ? "check" : "checks"}`,
                    agrees ? `${agrees} agree` : null,
                    differs ? `${differs} differ` : null,
                    undecided ? `${undecided} undecided` : null,
                  ].filter(Boolean);
                  return parts.join(" · ");
                })()}
              </p>
              {activeState.warnings.map((w, i) => (
                <div
                  key={i}
                  role="status"
                  className="db-check-banner"
                  data-check-banner={classifyMessage(w.message, w.code)}
                >
                  {w.message}
                </div>
              ))}
              <div className="db-scroll">
                <table
                  className="db-check-table"
                  aria-label="Engine check results"
                >
                  <thead>
                    <tr>
                      <th>State</th>
                      <th>Quantity</th>
                      <th className="db-num">Studio value</th>
                      <th className="db-num">Engine value</th>
                      <th>Units</th>
                      <th>Status</th>
                      <th>Message</th>
                    </tr>
                  </thead>
                  <tbody>
                    {activeState.checks.map((row, i) => {
                      const norm = normalizeStatus(row.status);
                      return (
                        <tr key={`${row.state}:${row.quantity}:${i}`}>
                          <th>{formatCheckState(row.state)}</th>
                          <td>{row.quantity}</td>
                          <td className="db-num db-mono">
                            {formatCheckValue(row.value)}
                          </td>
                          <td className="db-num db-mono">
                            {formatCheckValue(row.reference)}
                          </td>
                          <td>{formatCheckUnits(row.units)}</td>
                          <td>
                            <span
                              className="db-tag db-status"
                              data-status={norm}
                            >
                              {statusDisplay(row.status)}
                            </span>
                          </td>
                          <td>
                            {row.message
                              ? sanitizeServerMessage(row.message)
                              : "—"}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </>
          ) : activeState.warnings.length > 0 ? (
            activeState.warnings.map((w, i) => {
              const kind = classifyMessage(w.message, w.code);
              return (
                <div
                  key={i}
                  role={kind === "error" ? "alert" : "status"}
                  className="db-check-banner"
                  data-check-banner={kind}
                >
                  <strong>
                    {kind === "engine-missing"
                      ? "Engine unavailable"
                      : kind === "no-solution"
                        ? "No solution to check"
                        : "Check warning"}
                  </strong>{" "}
                  · {w.message}
                </div>
              );
            })
          ) : (
            <div
              role="status"
              className="db-check-banner"
              data-check-banner="no-solution"
            >
              <strong>No solution to check</strong> · Solve the flowsheet first,
              then run Check against Engine.
            </div>
          ))}
      </div>
    </section>
  );
}
