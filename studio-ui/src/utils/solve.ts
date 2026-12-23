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
            : "Did not converge";

  const parts = [statusText];

  if (lastSolve.iterations != null && Number.isFinite(lastSolve.iterations)) {
    const n = lastSolve.iterations;
    parts.push(`${n} ${n === 1 ? "iteration" : "iterations"}`);
  }

  if (lastSolve.maxResidual != null && Number.isFinite(lastSolve.maxResidual)) {
    const r = lastSolve.maxResidual;
    parts.push(`residual ${r === 0 ? "0" : r.toExponential(1)}`);
  }

  if (lastSolve.seconds != null && Number.isFinite(lastSolve.seconds)) {
    const s = lastSolve.seconds;
    parts.push(`${s < 10 ? s.toFixed(1) : Math.round(s)} s`);
  }

  return parts.join(" · ");
}
