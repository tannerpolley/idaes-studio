import type { LastSolve } from "../state/studioStore";
import { formatUnitName, label } from "./engineeringFormat";

const STAGE_LABELS: Record<string, string> = {
  starting: "Starting",
  queued: "Queued",
  running: "Running",
  precheck: "Checking model",
  warm_start: "Warm-starting recycle loops",
  tear_warm_start: "Warm-starting recycle loops",
  initialize: "Initializing equipment",
  unit_initialize: "Initializing equipment",
  scaling: "Scaling variables and equations",
  scale: "Scaling variables and equations",
  primary: "Solving flowsheet",
  solve: "Solving flowsheet",
  homotopy: "Running continuation",
  verify: "Verifying solution",
  error: "Error",
  skip_jacobian_inequalities: "Skipping inequality scaling",
};

export function stageLabel(stage: string): string {
  if (!stage) return "Running";
  const key = stage.toLowerCase();
  if (Object.hasOwn(STAGE_LABELS, key)) return STAGE_LABELS[key];

  const skipScaler = stage.match(/^skip_scaler_(.+)$/i);
  if (skipScaler) return "Skipping scaler for " + formatUnitName(skipScaler[1]);

  const homotopy = stage.match(/^homotopy_(\d+)_steps/i);
  if (homotopy) {
    const n = Number(homotopy[1]);
    return `Continuation (${n} ${n === 1 ? "step" : "steps"})`;
  }

  const pareto = stage.match(/^pareto_(\d+)$/i);
  if (pareto) return `Trade-off point ${Number(pareto[1]) + 1}`;

  if (/^primary_/i.test(stage)) return "Solving flowsheet";

  return label(stage);
}

const TERMINATIONS: Record<string, string> = {
  iterationLimit: "IPOPT reached its iteration limit",
  locallyInfeasible: "IPOPT found no feasible point nearby",
  provenInfeasible: "IPOPT reported that the model is infeasible",
  unbounded: "IPOPT reported that the model is unbounded",
  error: "IPOPT stopped with an error",
  unknown: "IPOPT did not report why it stopped",
};

/** Outcomes of IDAES continuation; IPOPT's own names never overlap these. */
const CONTINUATIONS: Record<string, string> = {
  infeasible: "Continuation could not solve its starting point",
  minStepLength: "Continuation reached its smallest step before the target",
  maxEvaluations: "Continuation reached its step limit before the target",
  other: "A continuation solve converged only with regularization, so it was not accepted",
};

/** IPOPT finished normally but Studio's own checks rejected the point. */
const failedChecks = (s: LastSolve) =>
  s.status === "failed" && s.termination === "convergenceCriteriaSatisfied";

/**
 * Only guided runs save an iterate or check the solution, and they restore the
 * earlier values whenever they fail.
 */
const restored = (s: LastSolve) => s.iterateRecovered || failedChecks(s);

/** One line on why the values on screen are not a solution, after a failure. */
export function failureHeadline(s: LastSolve): string {
  return `${failedChecks(s) ? "Failed solution checks" : "Did not converge"}: values shown are ${
    restored(s) ? "from before the run" : "not a solution"
  }`;
}

/** Why a run ended without a solution and what became of its final iterate. */
export function solveReason(s: LastSolve): string {
  if (s.status === "cancelled" || s.status === "timeout")
    return "Earlier values were restored.";
  if (s.status === "converged" || !s.termination) return "";
  // Continuation leaves the values of whichever step it stopped at.
  if (Object.hasOwn(CONTINUATIONS, s.termination))
    return (
      CONTINUATIONS[s.termination] +
      (restored(s) ? ". The final iterate was saved for diagnosis, not loaded." : ".")
    );
  const why = failedChecks(s)
    ? "IPOPT converged, but Studio rejected the result"
    : Object.hasOwn(TERMINATIONS, s.termination)
      ? TERMINATIONS[s.termination]
      : `Solver stopped: ${label(s.termination).toLowerCase()}`;
  return `${why}. The final iterate was ${
    restored(s) ? "saved for diagnosis, not loaded" : "not loaded"
  }.`;
}

export function solveSummary(lastSolve: LastSolve | null | undefined): string {
  if (!lastSolve) return "";

  const statusText =
    lastSolve.status === "converged"
      ? lastSolve.kind === "initialize"
        ? "Initialized"
        : "Converged"
      : lastSolve.status === "infeasible"
        ? "Infeasible"
        : lastSolve.status === "cancelled"
          ? "Stopped"
          : lastSolve.status === "timeout"
            ? "Timed out"
            : failedChecks(lastSolve)
              ? "Failed solution checks"
              : "Did not converge";

  const parts = [statusText];

  if (lastSolve.iterations != null && Number.isFinite(lastSolve.iterations)) {
    const n = lastSolve.iterations;
    parts.push(`${n} ${n === 1 ? "iteration" : "iterations"}`);
  }

  if (
    lastSolve.primalInfeasibility != null &&
    Number.isFinite(lastSolve.primalInfeasibility)
  ) {
    const r = lastSolve.primalInfeasibility;
    parts.push(`primal infeasibility ${r === 0 ? "0" : r.toExponential(1)}`);
  }

  if (lastSolve.seconds != null && Number.isFinite(lastSolve.seconds)) {
    const s = lastSolve.seconds;
    parts.push(`${s < 10 ? s.toFixed(1) : Math.round(s)} s`);
  }

  return parts.join(" · ");
}
