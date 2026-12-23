import { useEffect, useRef, useState } from "react";
import type { PropertyCheck, PropertyPackageInfo } from "../../api/contracts";
import type { MethodInfo, PackageSpec, SourceInfo } from "../../api/databank";
import { api } from "../../api/http";
import { useStudioStore } from "../../state/studioStore";
import {
  componentLabel,
  qualified,
  unitName,
} from "../../utils/engineeringFormat";
import { formatNumericValue } from "./labels";
import { methodAvailabilityText } from "./MethodSelector";
import { PackageCard } from "./PackageCard";
import { readableErrorMessage, sanitizeServerMessage } from "./serverMessage";

type CheckFailureKind = "engine-missing" | "no-solution" | "error";

type CheckState =
  | { phase: "idle"; forRev: number; forStateSeq: number }
  | { phase: "loading"; forRev: number; forStateSeq: number }
  | {
      phase: "done";
      forRev: number;
      forStateSeq: number;
      checks: PropertyCheck[];
      warnings: { code: string; message: string }[];
    }
  | {
      phase: "error";
      forRev: number;
      forStateSeq: number;
      kind: CheckFailureKind;
      message: string;
    };

const STATUS_LABEL = {
  agrees: "✓ Agrees",
  differs: "✕ Differs",
  undecided: "? Undecided",
};

const BANNER_TITLES: Record<CheckFailureKind, string> = {
  "engine-missing": "Engine unavailable",
  "no-solution": "No solution to check",
  error: "Check failed",
};

function formatCheckState(state: string): string {
  return /\bfs\.|properties\[|control_volume/i.test(state)
    ? qualified(state)
    : state;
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
  if (
    /no.*solution|not solved|unsolved|no solved|solve.*first/i.test(combined)
  ) {
    return "no-solution";
  }
  return "error";
}

function CheckBanner({
  kind,
  title,
  message,
  role,
}: {
  kind: CheckFailureKind;
  title?: string;
  message: string;
  role?: "alert" | "status";
}) {
  return (
    <div
      role={role ?? (kind === "error" ? "alert" : "status")}
      className="db-check-banner"
      data-check-banner={kind}
    >
      {title ? (
        <>
          <strong>{title}</strong>
          {message ? ` · ${message}` : ""}
        </>
      ) : (
        message
      )}
    </div>
  );
}

function summarizeChecks(checks: PropertyCheck[]): string {
  const agrees = checks.filter((c) => c.status === "agrees").length;
  const differs = checks.filter((c) => c.status === "differs").length;
  const undecided = checks.filter((c) => c.status === "undecided").length;
  return [
    `${checks.length} ${checks.length === 1 ? "check" : "checks"}`,
    agrees ? `${agrees} agree` : null,
    differs ? `${differs} differ` : null,
    undecided ? `${undecided} undecided` : null,
  ]
    .filter(Boolean)
    .join(" · ");
}

export function EngineVerification({
  packages,
  epcSaftMethod,
  specs,
  specsStatus = "loaded",
  sources = [],
  nameOf = componentLabel,
}: {
  packages: PropertyPackageInfo[];
  epcSaftMethod?: MethodInfo;
  specs?: ReadonlyMap<string, PackageSpec>;
  specsStatus?: "loading" | "loaded" | "error";
  sources?: SourceInfo[];
  nameOf?: (id: string) => string;
}) {
  const rev = useStudioStore((s) => s.rev);
  const stateSeq = useStudioStore((s) => s.stateSeq);
  const activeJob = useStudioStore((s) => s.activeJob);
  const preview = useStudioStore((s) => s.paretoPreviewSnapshot);
  const [checkState, setCheckState] = useState<CheckState>({
    phase: "idle",
    forRev: rev,
    forStateSeq: stateSeq,
  });
  const reqIdRef = useRef(0);
  useEffect(() => () => {
    reqIdRef.current += 1;
  }, []);

  if (!packages.length) return null;

  const methodUnavailable =
    epcSaftMethod != null &&
    (!epcSaftMethod.available || !epcSaftMethod.selectable);
  const methodAvailability = epcSaftMethod
    ? methodAvailabilityText(
        epcSaftMethod,
        epcSaftMethod.available && epcSaftMethod.selectable,
      )
    : null;

  const activeState: CheckState =
    checkState.forRev === rev && checkState.forStateSeq === stateSeq
      ? checkState
      : { phase: "idle", forRev: rev, forStateSeq: stateSeq };

  const busy = activeState.phase === "loading";
  const checkDisabled = busy || !!activeJob || !!preview || methodUnavailable;

  async function runCheck() {
    if (checkDisabled) return;
    const reqId = ++reqIdRef.current;
    const callRev = rev;
    const callSeq = stateSeq;
    setCheckState({ phase: "loading", forRev: callRev, forStateSeq: callSeq });
    try {
      const res = await api.diagnostics({ checks: ["property_reference"] });
      if (reqIdRef.current !== reqId) return;
      const report = res.report;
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
        forRev: res.rev,
        forStateSeq: res.state_seq,
        checks: report.property_checks ?? [],
        warnings,
      });
    } catch (err) {
      if (reqIdRef.current !== reqId) return;
      const msg = readableErrorMessage(
        err,
        "Could not run the Engine check. Verify the flowsheet and try again.",
      );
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
    <section className="db-engine-section" aria-labelledby="db-engine-heading">
      <div className="db-engine-header">
        <h3 id="db-engine-heading">ePC-SAFT Engine &amp; Parameter Sources</h3>
        <div className="db-engine-check-bar">
          <button
            type="button"
            className="db-check-btn"
            disabled={checkDisabled}
            aria-busy={busy}
            onClick={runCheck}
          >
            {busy ? "Checking against Engine…" : "Check against Engine"}
          </button>
          <p className="db-engine-scope">
            Compares vapor fraction, number of liquid phases and phase
            compositions, not duty, enthalpy or density.
          </p>
        </div>
      </div>

      {methodUnavailable && methodAvailability && (
        <CheckBanner
          kind="engine-missing"
          title={methodAvailability.status}
          message={methodAvailability.detail ?? ""}
          role="status"
        />
      )}

      <div aria-live="polite" className="db-check-results">
        {activeState.phase === "loading" && (
          <p role="status" className="db-check-note">
            Checking solved states against Engine…
          </p>
        )}

        {activeState.phase === "error" && (
          <CheckBanner
            kind={activeState.kind}
            title={BANNER_TITLES[activeState.kind]}
            message={activeState.message}
          />
        )}

        {activeState.phase === "done" &&
          (activeState.checks.length > 0 ? (
            <>
              <p role="status" className="db-check-summary">
                {summarizeChecks(activeState.checks)}
              </p>
              {activeState.warnings.map((w, i) => (
                <CheckBanner
                  key={i}
                  kind={classifyMessage(w.message, w.code)}
                  message={w.message}
                  role="status"
                />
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
                    {activeState.checks.map((row, i) => (
                      <tr key={`${row.state}:${row.quantity}:${i}`}>
                        <th>{formatCheckState(row.state)}</th>
                        <td>{row.quantity}</td>
                        <td className="db-num db-mono">
                          {formatNumericValue(row.value)}
                        </td>
                        <td className="db-num db-mono">
                          {formatNumericValue(row.reference)}
                        </td>
                        <td>{row.units ? unitName(row.units) : "—"}</td>
                        <td>
                          <span
                            className="db-tag db-status"
                            data-status={row.status}
                          >
                            {STATUS_LABEL[row.status]}
                          </span>
                        </td>
                        <td>
                          {row.message
                            ? sanitizeServerMessage(row.message)
                            : "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          ) : activeState.warnings.length > 0 ? (
            activeState.warnings.map((w, i) => {
              const kind = classifyMessage(w.message, w.code);
              return (
                <CheckBanner
                  key={i}
                  kind={kind}
                  title={
                    kind === "error" ? "Check warning" : BANNER_TITLES[kind]
                  }
                  message={w.message}
                />
              );
            })
          ) : (
            <CheckBanner
              kind="no-solution"
              title="No solution to check"
              message="Solve the flowsheet first, then run Check against Engine."
              role="status"
            />
          ))}
      </div>

      {packages.map((pkg) => (
        <PackageCard
          key={pkg.name}
          pkg={pkg}
          spec={specs?.get(pkg.name)}
          specsStatus={specsStatus}
          sources={sources}
          nameOf={nameOf}
        />
      ))}
    </section>
  );
}
