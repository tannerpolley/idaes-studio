import { useState } from "react";
import { useRecovery } from "./useRecovery";
import { StageLadder } from "./StageLadder";
import { AdvisorIssueList } from "./AdvisorIssueList";
import { CheckpointIndicator } from "./CheckpointIndicator";
import { plain } from "./labels";
import "./recovery.css";

export type RecoveryController = ReturnType<typeof useRecovery>;

export function RecoverySection({
  recovery,
  showAdvice = true,
}: {
  recovery: RecoveryController;
  showAdvice?: boolean;
}) {
  const {
    locked,
    run,
    report,
    advice,
    check,
    apply,
    restore,
    undo,
    result,
    error,
    running,
  } = recovery;
  const [toggleState, setToggleState] = useState<{
    key: string;
    open: boolean;
  } | null>(null);
  const activityKey = running
    ? "running"
    : report
      ? `report:${report.job_id}`
      : "idle";
  const defaultOpen = Boolean(report || running);
  const ladderOpen =
    toggleState && toggleState.key === activityKey
      ? toggleState.open
      : defaultOpen;

  return (
    <section className="rc-panel" aria-label="Convergence Recovery">
      <h3>Convergence Recovery</h3>
      <div className="rc-line">
        <button type="button" disabled={locked} onClick={run}>
          Recover &amp; Solve
        </button>
        <button type="button" disabled={locked} onClick={() => check("quick")}>
          Check Convergence
        </button>
        <button type="button" disabled={locked} onClick={() => check("full")}>
          Deep Check
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
      {report && <strong>{plain(report.message)}</strong>}
      <details className="rc-ladder-disclosure" open={ladderOpen}>
        <summary
          onClick={(e) => {
            e.preventDefault();
            setToggleState({ key: activityKey, open: !ladderOpen });
          }}
        >
          Recovery stages (7 steps)
        </summary>
        <StageLadder report={report} running={running} />
      </details>
      {report && (
        <CheckpointIndicator
          key={report.job_id}
          evidence={report.evidence}
          disabled={locked}
          restore={restore}
        />
      )}
      {showAdvice && result && (
        <div className="rc-line" role="status">
          {result}
          {undo && (
            <button type="button" disabled={locked} onClick={undo}>
              Undo
            </button>
          )}
        </div>
      )}
      {showAdvice && advice && (
        <AdvisorIssueList
          key={advice.generated_at}
          advice={advice}
          disabled={locked}
          apply={apply}
        />
      )}
    </section>
  );
}

export function RecoveryWizard() {
  const recovery = useRecovery();
  return <RecoverySection recovery={recovery} showAdvice />;
}
