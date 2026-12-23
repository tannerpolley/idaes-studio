import type {
  StageId,
  UnitInitResult,
  StageStatus,
  Severity,
  IssueKind,
  ActionKind,
  HazardItem,
} from "../../api/recovery";
import { message } from "../../utils/engineeringFormat";
export const stages: Record<StageId, string> = {
  precheck: "Check model",
  tear_warm_start: "Warm-start recycle loops",
  unit_initialize: "Initialize equipment",
  scale: "Scale variables and equations",
  solve: "Solve flowsheet",
  homotopy: "Continuation from an easier case",
  verify: "Verify residuals and balances",
};
export const initMethods: Record<UnitInitResult["method"], string> = {
  hook: "Custom initialization",
  default_initializer: "Default initializer",
  legacy_initialize: "Legacy initializer",
  block_triangularization: "Block triangularization",
  domain_reset_initialize: "Reset invalid guesses and initialized",
  feed_seeded: "Seeded from upstream feed",
  transfer_propagated: "Propagated across property boundary",
  none: "No initialization method",
};
export const statuses: Record<StageStatus, string> = {
  pending: "○ Pending",
  running: "◐ Running",
  ok: "● Done",
  skipped: "⊘ Skipped",
  failed: "✕ Failed",
  not_run: "– Not run",
};
export const severities: Record<Severity, string> = {
  critical: "Critical",
  warning: "Warning",
  info: "Note",
};
const kinds: Record<IssueKind | ActionKind | HazardItem["code"], string> = {
  dof_over: "Too many specifications",
  dof_under: "Missing specifications",
  structural_singular: "Dependent equations",
  near_singular: "Nearly dependent equations",
  degenerate_equations: "Redundant equations",
  badly_scaled_variable: "Poorly scaled variable",
  badly_scaled_equation: "Poorly scaled equation",
  at_bound: "Variable at a limit",
  fixed_out_of_bounds: "Fixed specification outside limits",
  large_residual: "Large equation imbalance",
  initialization_failed: "Initialization failed",
  solver_failure: "Solver failed",
  known_benign: "Known harmless condition",
  rescale_unit: "Rescale equipment",
  rescale_flowsheet: "Rescale flowsheet",
  relax_bound: "Relax limit",
  reinitialize_unit: "Initialize equipment again",
  flip_spec: "Change specification",
  vapor_only_phase_equilibrium: "Vapor-only phase equilibrium",
  mixed_inequality_jacobian: "Mixed equality and inequality equations",
  tiny_reference_value: "Very small reference value",
  condition_worsened: "Conditioning worsened",
  jacobian_unavailable: "Jacobian unavailable",
};
const stopped = "Solver stopped before converging";
const terms: Record<string, string> = {
  locallyInfeasible: "Solver found the equations locally infeasible",
  infeasible: "Solver found no feasible solution",
  optimal: "Solver converged",
  locallyOptimal: "Solver converged locally",
  maxIterations: "Solver reached the iteration limit",
  maxTimeLimit: "Solver reached the time limit",
  restorationFailed: "Solver could not restore feasibility",
};
export function termination(value: string) {
  return Object.hasOwn(terms, value) ? terms[value] : stopped;
}
const names: Record<string, string> = {
  ...kinds,
  ...stages,
  ...terms,
  ...initMethods,
};
export function plain(value: string) {
  if (Object.hasOwn(names, value)) return names[value];
  return value
    .replace(
      /\bfs\.[\w]+(?:\[[^\]]*\])?(?:\.[\w]+(?:\[[^\]]*\])?)*|\b\w+_\w+\b/g,
      (key) =>
        Object.hasOwn(names, key)
          ? names[key]
          : message(key).replaceAll("_", " "),
    )
    .replace(/\b[a-z]+(?:[A-Z]\w+)+\b/g, termination);
}
