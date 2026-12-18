import { useRecovery } from "./useRecovery";
import { StageLadder } from "./StageLadder";
import { AdvisorIssueList } from "./AdvisorIssueList";
import { CheckpointIndicator } from "./CheckpointIndicator";
import { plain } from "./labels";
import "./recovery.css";

export function RecoveryWizard() {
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
  } = useRecovery();
  return (
    <section className="rc-panel" aria-label="Convergence Recovery">
      <h3>Convergence Recovery</h3>
      <div className="rc-line">
        <button disabled={locked} onClick={run}>
          Recover &amp; Solve
        </button>
        <button disabled={locked} onClick={() => check("quick")}>
          Check Convergence
        </button>
        <button disabled={locked} onClick={() => check("full")}>
          Deep Check
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
      {report && <strong>{plain(report.message)}</strong>}
      <StageLadder report={report} running={running} />
      {report && (
        <CheckpointIndicator
          key={report.job_id}
          evidence={report.evidence}
          disabled={locked}
          restore={restore}
        />
      )}
      {result && (
        <div className="rc-line" role="status">
          {result}
          {undo && (
            <button disabled={locked} onClick={undo}>
              Undo
            </button>
          )}
        </div>
      )}
      {advice && (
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
