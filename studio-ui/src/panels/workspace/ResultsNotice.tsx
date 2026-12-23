import * as commands from "../../state/commands";
import {
  isFullySpecified,
  isLocked,
  isStale,
  isUnverified,
  setStudio,
  useStudioStore,
} from "../../state/studioStore";
import { runAction } from "../../shell/MenuBar";
import { resultsNote } from "./StreamTable";
import "./workspace.css";

/** Says why the values are not the current solution and offers the next step. */
export function ResultsNotice() {
  const s = useStudioStore();
  const note = resultsNote(s);
  if (!note) return null;
  // The status strip above already reruns a model that was edited.
  if (isStale(s))
    return (
      <p className="results-note" role="status">
        {note}
      </p>
    );
  const failed =
    s.lastSolve?.status === "failed" || s.lastSolve?.status === "infeasible";
  return (
    <div className="results-note">
      <span role="status">{note}</span>
      <span className="note-actions" data-no-copy>
        {failed || !isFullySpecified(s) ? (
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
            onClick={() => setStudio({ leftRailOpen: true, leftRailTab: "Snapshots" })}
          >
            Snapshots
          </button>
        )}
      </span>
    </div>
  );
}
