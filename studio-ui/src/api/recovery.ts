import { sessionToken } from "./http";
import type { SolveRunRecord, ErrorDetail, PatchResult } from "./contracts";
export type SolveStatus =
  "converged" | "failed" | "infeasible" | "cancelled" | "timeout";
export type StageId =
  | "precheck"
  | "tear_warm_start"
  | "unit_initialize"
  | "scale"
  | "solve"
  | "homotopy"
  | "verify";
export type PlanStage = Exclude<StageId, "precheck" | "verify">;
export type StageStatus =
  "pending" | "running" | "ok" | "skipped" | "failed" | "not_run";
export interface HomotopySpec {
  variables: string[];
  targets: number[];
  anchors?: number[] | null;
}
export interface RecoveryPlan {
  stages?: PlanStage[];
  units?: string[];
  use_hooks?: boolean;
  tol?: number;
  max_iter?: number;
  homotopy?: HomotopySpec | null;
  tear_method?: "Wegstein" | "Direct";
  tear_iter_lim?: number;
  tear_tol?: number;
  jacobian_size_limit?: number;
  remediation_id?: string | null;
}
export interface TearSummary {
  tear_arcs: string[];
  order: string[][];
  iterations: number | null;
  final_error: number | null;
  converged: boolean;
  method: string;
  guess_source: "feed" | "current" | "default" | null;
}
export interface UnitInitResult {
  unit_id: string;
  method:
    | "hook"
    | "default_initializer"
    | "legacy_initialize"
    | "block_triangularization"
    | "domain_reset_initialize"
    | "feed_seeded"
    | "transfer_propagated"
    | "none";
  status: "ok" | "failed";
  message: string | null;
}
export interface SkipItem {
  unit_id: string;
  reason_code:
    "vapor_only_phase_equilibrium" | "scaler_error" | "legacy_present";
  message: string;
}
export interface HazardItem {
  code:
    | "vapor_only_phase_equilibrium"
    | "mixed_inequality_jacobian"
    | "tiny_reference_value"
    | "condition_worsened"
    | "jacobian_unavailable";
  message: string;
  unit_id: string | null;
  count: number;
}
export interface ScalingTelemetry {
  mechanism: "custom_scaler" | "legacy_present" | "auto_only";
  units_scaled: string[];
  units_skipped: SkipItem[];
  hazards: HazardItem[];
  variables_scaled: number;
  constraints_scaled: number;
  condition_before: number | null;
  condition_after: number | null;
  reverted: boolean;
}
export interface SolveTelemetry {
  status: SolveStatus;
  termination: string | null;
  iterations: number | null;
  restoration_entered: boolean;
  restoration_iterations: number;
  final_inf_pr: number | null;
  final_inf_du: number | null;
  max_scaled_residual: number | null;
  max_unscaled_residual: number | null;
  max_relative_residual: number | null;
  worst_equation: string | null;
  active_bounds: number;
  ipopt_options: Record<string, unknown>;
  iterate_recovered: boolean;
}
export interface HomotopyVar {
  name: string;
  anchor: number;
  target: number;
  units: string | null;
}
export interface HomotopyTelemetry {
  anchor_source:
    | "user"
    | "last_converged_snapshot"
    | "recycle_split"
    | "reaction_extent"
    | null;
  candidates_tried: string[];
  variables: HomotopyVar[];
  anchor_converged: boolean;
  progress: number;
  steps: number;
  termination: string | null;
}
export interface StageRecord {
  id: StageId;
  status: StageStatus;
  summary: string;
  started_at: string | null;
  finished_at: string | null;
  wall_s: number | null;
  checkpoint: string | null;
  log_range: [number, number] | null;
  tear: TearSummary | null;
  units: UnitInitResult[];
  scaling: ScalingTelemetry | null;
  solve: SolveTelemetry | null;
  homotopy: HomotopyTelemetry | null;
}
export interface Verification {
  tol: number;
  passed: boolean;
  max_scaled_residual: number | null;
  max_unscaled_residual: number | null;
  max_relative_residual: number | null;
  worst_equation: string | null;
  bound_violations: number;
  tight_tol_max_rel_change: number | null;
}
export interface EvidenceIndex {
  job_dir: string;
  pre_snapshot: string;
  failed_snapshot: string | null;
  stage_checkpoints: string[];
  ipopt_log: string;
  trace: string;
  failed_iterate: string | null;
  diagnostics: string | null;
}
export interface RecoveryReport {
  job_id: string;
  plan: RecoveryPlan;
  status: SolveStatus;
  rev: number;
  state_seq: number;
  struct_hash: string;
  started_at: string;
  finished_at: string | null;
  stages: StageRecord[];
  verification: Verification | null;
  continuation_dependent: boolean;
  evidence: EvidenceIndex;
  message: string;
}
export interface RecoveryRunInput {
  plan?: RecoveryPlan;
  wait?: boolean;
  timeout_s?: number;
}
export interface RecoveryRunOutput {
  job_id: string;
  status: SolveStatus | "queued" | "running";
  run: SolveRunRecord | null;
  report: RecoveryReport | null;
  error: ErrorDetail | null;
}
export interface RecoveryJobSummary {
  job_id: string;
  status: SolveStatus;
  started_at: string;
  failed_stage: StageId | null;
  pre_snapshot: string;
  failed_snapshot: string | null;
}
export type Severity = "critical" | "warning" | "info";
export type IssueKind =
  | "dof_over"
  | "dof_under"
  | "structural_singular"
  | "near_singular"
  | "degenerate_equations"
  | "badly_scaled_variable"
  | "badly_scaled_equation"
  | "at_bound"
  | "fixed_out_of_bounds"
  | "large_residual"
  | "initialization_failed"
  | "solver_failure"
  | "known_benign";
export type ActionKind =
  | "rescale_unit"
  | "rescale_flowsheet"
  | "relax_bound"
  | "reinitialize_unit"
  | "flip_spec";
export interface EvidenceMetric {
  label: string;
  value: number | null;
  display: string;
  threshold: string | null;
}
export interface TechnicalRef {
  kind: "variable" | "equation";
  name: string;
}
export type ActionParams =
  | { kind: "rescale_unit"; unit_id: string }
  | { kind: "rescale_flowsheet" }
  | { kind: "reinitialize_unit"; unit_id: string }
  | {
      kind: "relax_bound";
      target: string;
      side: "lb" | "ub";
      current: number;
      proposed: number;
      units: string | null;
    }
  | {
      kind: "flip_spec";
      unfix_target: string | null;
      fix_target: string | null;
      fix_value: number | null;
      units: string | null;
    };
export interface RemediationAction {
  action_id: string;
  kind: ActionKind;
  title: string;
  description: string;
  params: ActionParams;
  risk: "safe" | "changes_specs";
  requires_confirmation: boolean;
  rollback: "undo" | "snapshot";
}
export interface AdvisorIssue {
  issue_id: string;
  kind: IssueKind;
  severity: Severity;
  unit_id: string | null;
  unit_type_id: string | null;
  arc_id: string | null;
  related_unit_ids: string[];
  equipment_label: string;
  title: string;
  explanation: string;
  evidence: EvidenceMetric[];
  refs: TechnicalRef[];
  actions: RemediationAction[];
}
export interface AdvisorReport {
  rev: number;
  state_seq: number;
  struct_hash: string;
  generated_at: string;
  depth: "quick" | "full";
  stale_while_running: boolean;
  dof: number;
  condition_number: number | null;
  summary: string;
  issues: AdvisorIssue[];
  flowsheet_actions: RemediationAction[];
  checks_run: string[];
  checks_failed: string[];
  latest_recovery_job: string | null;
}
export interface AdviseInput {
  depth?: "quick" | "full";
}
export interface RemediateInput {
  action: RemediationAction;
  expected_rev: number;
  expected_state_seq: number;
  then_solve?: boolean;
}
export interface RemediationResult {
  remediation_id: string;
  kind: ActionKind;
  status: "applied" | "failed" | "rejected";
  checkpoint: string;
  rollback: "undo" | "snapshot";
  patch: PatchResult | null;
  run: RecoveryRunOutput | null;
  message: string;
}
export interface RollbackInput {
  remediation_id: string;
}
export interface RollbackResult {
  remediation_id: string;
  method: "undo" | "snapshot";
  status: "rolled_back" | "rejected";
  message: string;
}

async function request<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch("/api/recovery/" + path, {
    method: body === undefined ? "GET" : "POST",
    headers: {
      Authorization: "Bearer " + sessionToken(),
      ...(body === undefined ? {} : { "Content-Type": "application/json" }),
    },
    body: JSON.stringify(body),
  });
  if (!response.ok)
    throw Object.assign(
      new Error(response.status + " " + (await response.text())),
      { status: response.status },
    );
  return response.json();
}
export const recoveryApi = {
  run: (body: RecoveryRunInput) => request<RecoveryRunOutput>("run", body),
  report: (jobId: string) =>
    request<RecoveryReport>("jobs/" + encodeURIComponent(jobId)),
  jobs: (limit = 20) => request<RecoveryJobSummary[]>("jobs?limit=" + limit),
  advise: (body: AdviseInput) => request<AdvisorReport>("advise", body),
  remediate: (body: RemediateInput) =>
    request<RemediationResult>("remediate", body),
  rollback: (body: RollbackInput) => request<RollbackResult>("rollback", body),
};
export const stageIds = [
  "precheck",
  "tear_warm_start",
  "unit_initialize",
  "scale",
  "solve",
  "homotopy",
  "verify",
] as const satisfies readonly StageId[];
export function parseRecoveryStage(
  stage: string,
): { id: StageId; unitId: string | null } | null {
  const [prefix, key, unit, extra] = stage.split(":");
  const id = stageIds.find((value) => value === key);
  return prefix === "recovery" && id && extra === undefined && unit !== ""
    ? { id, unitId: unit ?? null }
    : null;
}
