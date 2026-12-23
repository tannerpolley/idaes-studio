import * as commands from "../../state/commands";
import { openSnapshots, snapshotsOpen } from "../../state/navigation";
import {
  isFullySpecified,
  isLocked,
  isStale,
  isUnverified,
  useStudioStore,
} from "../../state/studioStore";
import { runAction } from "../../shell/MenuBar";
import { resultsNote } from "./StreamTable";
import "./workspace.css";

/**
 * Says why the values are not the current solution and offers the next step.
 * Not a live region: the status strip already announces the same change.
 */
export function ResultsNotice() {
  const s = useStudioStore();
  const note = resultsNote(s);
  if (!note) return null;
  // The status strip above already reruns a model that was edited.
  if (isStale(s)) return <p className="results-note">{note}</p>;
  const last = s.lastSolve;
  const failed = last?.status === "failed" || last?.status === "infeasible";
  // An edit after the failure needs a new run, as the status strip says.
  const activeFailure = failed && s.rev <= last.rev;
  return (
    <div className="results-note">
      <span>{note}</span>
      <span className="note-actions" data-no-copy>
        {activeFailure || !isFullySpecified(s) ? (
          <button
            type="button"
            onClick={() => commands.openResults("Diagnostics")}
          >
            Open Diagnostics
          </button>
        ) : (
          <button
            type="button"
            disabled={isLocked(s)}
            onClick={() => runAction(commands.solve)}
          >
            {s.projection?.mode === "optimize"
              ? "Run Optimization"
              : "Run Simulation"}
          </button>
        )}
        {!failed && isUnverified(s) && (
          <button
            type="button"
            aria-expanded={snapshotsOpen(s)}
            onClick={openSnapshots}
          >
            Snapshots
          </button>
        )}
      </span>
    </div>
  );
}
