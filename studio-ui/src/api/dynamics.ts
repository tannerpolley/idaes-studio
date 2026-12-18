import { sessionToken } from "./http";
import type { SnapshotManageOutput } from "./contracts";
export type Q = { value: number; units: string };
export type Target = {
  unit: string;
  variable: string;
  component?: string | null;
};
export type Grid =
  | { method: "dae.finite_difference"; nfe: number; scheme: "BACKWARD" }
  | {
      method: "dae.collocation";
      nfe: number;
      ncp: number;
      scheme: "LAGRANGE-RADAU";
    };
export type Vessel = { unit: string; phase: string; volume: Q };
export type Step = { type: "step"; target: Target; start: number; change: Q };
export type Ramp = {
  type: "ramp";
  target: Target;
  start: number;
  end: number;
  change: Q;
};
export type Controller = {
  id: string;
  controller_type: "P" | "PI" | "PID";
  cv: Target;
  mv: Target;
  setpoint: Q;
  gain_p: Q;
  gain_i?: Q | null;
  gain_d?: Q | null;
  mv_bounds?: { lower: number; upper: number; units: string } | null;
  antiwindup: "NONE" | "BACK_CALCULATION" | "CONDITIONAL_INTEGRATION";
  gain_b?: Q | null;
};
export type DynamicSpec = {
  t_start: number;
  initial_time: number;
  t_end: number;
  time_units: "s" | "min" | "h";
  discretization: Grid;
  holdups: Vessel[];
  disturbances: (Step | Ramp)[];
  controllers: Controller[];
};
export type Config = {
  rev: number;
  state_seq: number;
  struct_hash: string;
  dynamic: DynamicSpec | null;
  units: string[];
  template_yaml: string;
};
export type Trial = {
  rev: number;
  state_seq: number;
  snapshot?: string | null;
  dynamic?: DynamicSpec | null;
};
export type RunInput = Trial & { wait?: boolean };
export type StepInput = RunInput & { step: Step };
export type RunKey = { run_id: string };
export type Seed = {
  rev: number;
  state_seq: number;
  struct_hash: string;
  snapshot: string | null;
  dof: number;
  units_ok: boolean;
  max_relative_residual: number;
  values: { target: Target; value: number; units: string }[];
};
export type Trace = {
  id: string;
  label: string;
  unit: string;
  kind: "cv" | "mv" | "holdup" | "input";
  controller_id: string | null;
  units: string;
  values: number[];
  setpoint: number | null;
  lower: number | null;
  upper: number | null;
};
export type Metric = {
  controller_id: string;
  peak_deviation: number;
  overshoot: number;
  settling_time: number | null;
};
export type Checks = {
  steady_dof: number;
  plant_dof: number;
  controller_dof: number;
  grid_dof: number;
  units_ok: boolean;
  bounds_ok: boolean;
  residuals_ok: boolean;
  material_ok: boolean;
  energy_ok: boolean;
  max_raw_residual: number | null;
  max_relative_residual: number | null;
  worst_equation: string | null;
  max_material_mol_s: number | null;
  max_energy_w: number | null;
};
export type Problem = {
  code: string;
  message: string;
  details: Record<string, unknown>;
};
export type Run = {
  run_id: string;
  rev: number;
  state_seq: number;
  struct_hash: string;
  snapshot: string | null;
  dynamic: DynamicSpec;
  status: "running" | "converged" | "failed" | "timeout";
  stage: "seed" | "build" | "initialize" | "solve" | "verify" | "finished";
  seed: Seed | null;
  time: number[];
  series: Trace[];
  metrics: Metric[];
  checks: Checks | null;
  elapsed_s: number;
  error: Problem | null;
};

async function request<T>(
  path: string,
  body?: Trial,
  signal?: AbortSignal,
): Promise<T> {
  const response = await fetch("/api/" + path, {
    signal,
    method: body ? "POST" : "GET",
    headers: {
      Authorization: "Bearer " + sessionToken(),
      ...(body ? { "Content-Type": "application/json" } : {}),
    },
    body: JSON.stringify(body, (_, v) => (v === null ? undefined : v)),
  });
  const data = await response.json();
  if (!response.ok) {
    if (data.error) throw data.error;
    const detail = data.detail;
    throw {
      code: "VALIDATION_ERROR",
      message: Array.isArray(detail)
        ? detail
            .map(({ loc, msg }) => [...loc.slice(1), msg].join(" · "))
            .join(". ")
        : "Unable to process these settings.",
      details: { detail },
    } satisfies Problem;
  }
  return data;
}
export const dynamics = {
  config: (signal?: AbortSignal) =>
    request<Config>("dynamics/config", undefined, signal),
  snapshots: (signal?: AbortSignal) =>
    request<SnapshotManageOutput>("snapshots", undefined, signal),
  seed: (input: Trial, signal?: AbortSignal) =>
    request<Seed>("dynamics/seed", input, signal),
  run: (input: RunInput) => request<Run>("dynamics/run", input),
  step: (input: StepInput) => request<Run>("dynamics/step-test", input),
  trajectory: ({ run_id }: RunKey, signal?: AbortSignal) =>
    request<Run>(
      "dynamics/runs/" + encodeURIComponent(run_id),
      undefined,
      signal,
    ),
};
