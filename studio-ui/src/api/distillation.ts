import { sessionToken } from "./http";
export type Composition = Record<string, number>;
export type NullableComposition = Record<string, number | null>;

export type StageRole =
  "condenser" | "rectification" | "feed" | "stripping" | "reboiler";

export interface ColumnInfo {
  unit_id: string;
  components: string[];
  number_of_trays: number;
  feed_tray_location: number;
  condenser_type: "totalCondenser" | "partialCondenser";
  temperature_spec: "atBubblePoint" | "customTemperature";
  has_pressure_change: boolean;
  has_heat_transfer: boolean;
  has_liquid_side_draw: boolean;
  has_vapor_side_draw: boolean;
  fug_available: boolean;
  fug_unavailable_reason: string | null;
}

export interface ColumnList {
  rev: number;
  state_seq: number;
  columns: ColumnInfo[];
}

export interface Stage {
  stage_index: number;
  idaes_tray_index: number | null;
  role: StageRole;
  temperature_K: number;
  pressure_Pa: number;
  x: NullableComposition;
  y: NullableComposition;
  k_values: NullableComposition;
  liquid_flow_mol_s: number;
  vapor_flow_mol_s: number;
  heat_duty_W: number | null;
  pressure_drop_Pa: number | null;
}

export interface Product {
  flow_mol_s: number;
  mole_frac: Composition;
  recovery: NullableComposition;
}

export interface Balances {
  molar_residual_mol_s: number;
  mass_residual_kg_s: number;
  energy_residual_W: number;
  component_residual_mol_s: Composition;
  relative_molar: number;
  relative_mass: number;
  relative_energy: number;
  relative_component: NullableComposition;
  passed: boolean;
}

export interface ColumnSummary {
  reflux_ratio: number;
  boilup_ratio: number;
  condenser_duty_W: number;
  reboiler_duty_W: number;
  distillate: Product;
  bottoms: Product;
  vapor_product: Product | null;
  balances: Balances;
}

export interface Profile {
  rev: number;
  state_seq: number;
  column: ColumnInfo;
  status: "unsolved" | "converged" | "failed" | "unverified";
  stages: Stage[];
  summary: ColumnSummary | null;
  warnings: string[];
}

export type FugTargets =
  | {
      kind: "recovery";
      light_to_distillate: number;
      heavy_to_bottoms: number;
    }
  | {
      kind: "purity";
      distillate_light: number;
      bottoms_heavy: number;
    };

export interface FugInput {
  expected_rev: number;
  expected_state_seq: number;
  light_key: string;
  heavy_key: string;
  targets: FugTargets;
  reflux_ratio: number;
  q?: number | null;
}

export interface FugEstimate {
  rev: number;
  state_seq: number;
  unit_id: string;
  light_key: string;
  heavy_key: string;
  q: number;
  q_source: "flash" | "specified";
  equilibrium_temperature_K: number;
  equilibrium_pressure_Pa: number;
  relative_volatility: Composition;
  n_min: number;
  theta: number;
  r_min: number;
  reflux_ratio: number;
  n_equilibrium: number;
  recommended_trays: number;
  recommended_feed_tray: number;
  distillate: Product;
  bottoms: Product;
  warnings: string[];
}

export interface WarmStartResult {
  initialization_job_id: string;
  solve_job_id: string | null;
  status: "converged" | "failed" | "infeasible" | "cancelled" | "timeout";
  estimate: FugEstimate;
  profile: Profile | null;
  message: string | null;
}
async function request<T>(
  path: string,
  signal?: AbortSignal,
  input?: FugInput,
): Promise<T> {
  const response = await fetch("/api/distillation/" + path, {
    signal,
    method: input ? "POST" : "GET",
    headers: {
      Authorization: "Bearer " + sessionToken(),
      ...(input ? { "Content-Type": "application/json" } : {}),
    },
    body: JSON.stringify(input),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    const detail = error?.detail?.message ?? error?.detail ?? error?.message;
    const fallback: Record<number, string> = {
      404: "The selected column is unavailable.",
      409: "The model changed or a calculation is running. Refresh and try again.",
      422: "Check the component keys, separation targets and reflux ratio.",
    };
    throw new Error(
      typeof detail === "string"
        ? detail
        : (fallback[response.status] ??
            "Column calculation unavailable (" + response.status + ")."),
    );
  }
  return response.json();
}
export const listDistillationColumns = (signal?: AbortSignal) =>
  request<ColumnList>("columns", signal);
export const getDistillationProfile = (unitId: string, signal?: AbortSignal) =>
  request<Profile>(encodeURIComponent(unitId) + "/profile", signal);
export const calculateDistillationFug = (
  unitId: string,
  input: FugInput,
  signal?: AbortSignal,
) => request<FugEstimate>(encodeURIComponent(unitId) + "/fug", signal, input);
export const warmStartDistillationColumn = (
  unitId: string,
  input: FugInput,
  signal?: AbortSignal,
) =>
  request<WarmStartResult>(
    encodeURIComponent(unitId) + "/warm-start",
    signal,
    input,
  );
