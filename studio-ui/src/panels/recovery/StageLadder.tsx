import {
  stageIds,
  type RecoveryReport,
  type StageRecord,
  type Verification,
  type parseRecoveryStage,
} from "../../api/recovery";
import { focusUnit, openRef } from "../../state/navigation";
import { formatUnitName, qualified } from "../../utils/engineeringFormat";
import { initMethods, plain, stages, statuses, termination } from "./labels";

const COUNT_KEYS = new Set([
  "Iterations",
  "Variables scaled",
  "Equations scaled",
  "Restoration iterations",
  "Active bounds",
  "Continuation steps",
  "Bound violations",
]);

function Metrics({
  stage,
  verification,
}: {
  stage: StageRecord;
  verification?: Verification | null;
}) {
  const { tear, scaling, solve, homotopy } = stage;
  const numbers: Record<string, number | null | undefined> = {
    "Time (s)": stage.wall_s,
    Iterations: tear?.iterations ?? solve?.iterations,
    "Final error": tear?.final_error,
    "Variables scaled": scaling?.variables_scaled,
    "Equations scaled": scaling?.constraints_scaled,
    "Condition before": scaling?.condition_before,
    "Condition after": scaling?.condition_after,
    "Restoration iterations": solve?.restoration_iterations,
    "Primal infeasibility": solve?.final_inf_pr,
    "Dual infeasibility": solve?.final_inf_du,
    "Active bounds": solve?.active_bounds,
    "Scaled residual": (solve ?? verification)?.max_scaled_residual,
    "Unscaled residual": (solve ?? verification)?.max_unscaled_residual,
    "Relative residual": (solve ?? verification)?.max_relative_residual,
    "Continuation steps": homotopy?.steps,
    Progress: homotopy?.progress,
    Tolerance: verification?.tol,
    "Bound violations": verification?.bound_violations,
    "Relative change": verification?.tight_tol_max_rel_change,
  };
  const term = solve?.termination ?? homotopy?.termination;
  const worst = (solve ?? verification)?.worst_equation;
  const entries = Object.entries(numbers).filter(([, value]) => value != null);
  if (!entries.length && !stage.units.length && !scaling && !term && !worst)
    return null;
  return (
    <details>
      <summary>Technical details</summary>
      {entries.map(([key, value]) => (
        <div key={key}>
          {key}:{" "}
          <span className="rc-value">
            {COUNT_KEYS.has(key) ? String(value) : value!.toPrecision(3)}
          </span>
        </div>
      ))}
      {term && <div>{termination(term)}</div>}
      {worst && (
        <div className="rc-metric-ref">
          <span>Largest imbalance:</span>
          <button
            type="button"
            className="rc-ref"
            onClick={() => openRef({ kind: "equation", name: worst })}
          >
            {qualified(worst)}
          </button>
        </div>
      )}
      {stage.units.map((unit, i) => (
        <div key={`${unit.unit_id}-${i}`} className="rc-metric-ref">
          {unit.unit_id ? (
            <>
              <button
                type="button"
                className="rc-ref"
                onClick={() => focusUnit(unit.unit_id)}
              >
                {formatUnitName(unit.unit_id)}
              </button>
              {" · "}
            </>
          ) : null}
          {statuses[unit.status]} · {initMethods[unit.method]}
          {unit.message && ` · ${plain(unit.message)}`}
        </div>
      ))}
      {scaling?.units_scaled.map((id) => (
        <div key={id} className="rc-metric-ref">
          <button
            type="button"
            className="rc-ref"
            onClick={() => focusUnit(id)}
          >
            {formatUnitName(id)}
          </button>
          {" · Scaled"}
        </div>
      ))}
      {scaling?.units_skipped.map((item) => (
        <div key={item.unit_id} className="rc-metric-ref">
          <button
            type="button"
            className="rc-ref"
            onClick={() => focusUnit(item.unit_id)}
          >
            {formatUnitName(item.unit_id)}
          </button>
          {" · "}
          {plain(item.message)}
        </div>
      ))}
      {scaling?.hazards.map((item, i) => (
        <div key={i} className="rc-metric-ref">
          {item.unit_id ? (
            <>
              <button
                type="button"
                className="rc-ref"
                onClick={() => focusUnit(item.unit_id!)}
              >
                {formatUnitName(item.unit_id)}
              </button>
              {" · "}
            </>
          ) : null}
          {plain(item.message || item.code)}
        </div>
      ))}
      {scaling?.reverted && <div>Previous scaling restored</div>}
    </details>
  );
}

export function StageLadder({
  report,
  running,
}: {
  report?: RecoveryReport;
  running?: ReturnType<typeof parseRecoveryStage>;
}) {
  return (
    <ol className="rc-ladder" aria-live="polite">
      {stageIds.map((id) => {
        const stage = report?.stages.find((row) => row.id === id);
        const live = running?.id === id;
        const status = live
          ? "running"
          : (stage?.status ?? (report ? "not_run" : "pending"));
        return (
          <li key={id}>
            <div className="rc-row">
              <strong>{stages[id]}</strong>
              <span>{statuses[status]}</span>
            </div>
            {live && running.unitId && (
              <p>{plain(formatUnitName(running.unitId))}</p>
            )}
            {stage && (
              <>
                <p>{plain(stage.summary)}</p>
                <Metrics
                  stage={stage}
                  verification={id === "verify" ? report?.verification : null}
                />
              </>
            )}
          </li>
        );
      })}
    </ol>
  );
}
