import { sessionToken } from "./http";
export type P = "illustrative" | "user_supplied" | "library_default";
export type Tag = { provenance: P; source?: string };
export type A = Tag & { value: number };
export type Kwarg =
  | boolean
  | number
  | string
  | { target: string }
  | { value: number; unit: string }
  | string[];
export const quantities = ["kWh", "GJ", "m**3", "kg", "mol", "kmol"] as const;
export type Quantity = (typeof quantities)[number];
export type Utility = {
  kind: "electricity" | "steam" | "cooling_water" | "fuel" | "feedstock";
  terms: { target: string; sign: 1 | -1 }[];
  unit: Quantity;
  rate: A;
};
export type CostingSpec = {
  package: PackageId;
  scope: Tag & { isbl: string; osbl: string };
  basis: {
    base_currency: "USD";
    base_year: number;
    target_year: number;
    cepci_base: A;
    cepci_target: A;
  };
  finance: {
    lifetime_years: A;
    discount_rate: A;
    tax_rate: A;
    installation: {
      kind: "lang" | "tic" | "bare_module" | "package";
      factor: A;
    };
    working_capital_fraction: A;
    fixed_om_fraction: A;
    depreciation_years: A;
  } & (
    | { operating_hours: A; capacity_factor?: never }
    | { capacity_factor: A; operating_hours?: never }
  );
  units: Record<
    string,
    Tag & { method: string; kwargs?: Record<string, Kwarg> }
  >;
  utilities: Record<string, Utility>;
  product: Tag & {
    metric: "MPSP" | "LCOW" | "LCOE";
    target: string;
    unit: Quantity;
    sale_price?: A | null;
  };
};
export type PackageId = "idaes_sslw" | "watertap" | "prommis" | "custom";
export type Packages = {
  rev: number;
  state_seq: number;
  costing: CostingSpec | null;
  indices: { year: number; cepci: number }[];
  packages: Package[];
  targets: Target[];
};
export type Package = {
  id: PackageId;
  available: boolean;
  version: string | null;
  reason: string | null;
  base_year: number | null;
  methods: Method[];
};
export type Method = {
  id: string;
  label: string;
  unit_ids: string[];
  kwargs: Arg[];
};
export type Arg = {
  name: string;
  label: string;
  kind:
    | "enum"
    | "boolean"
    | "number"
    | "integer"
    | "target"
    | "quantity"
    | "strings";
  required: boolean;
  choices: string[];
  default: Kwarg | null;
};
export type Target = {
  target: string;
  label: string;
  unit_id: string | null;
  units: string;
  fixed: boolean;
  value: number | null;
  can_sweep: boolean;
};
export type Run = { expected_rev: number; costing?: CostingSpec };
export type Kpi =
  | "total_capex"
  | "annual_opex"
  | "annualized_capex"
  | "levelized_cost"
  | "npv"
  | "irr";
export type Amount = {
  value: number | null;
  units: string;
  provenance: P[];
  reason: string | null;
};
export type Diagnostic = {
  stage: string;
  code: string;
  message: string;
  worst_equation: string | null;
  max_scaled_residual: number | null;
  bound_violations: number | null;
};
export type Evaluation = {
  rev: number;
  state_seq: number;
  costing: CostingSpec;
  status: "ok" | "failed";
  diagnostics: Diagnostic[];
  warnings: string[];
  kpis: Record<Kpi, Amount>;
  production: Amount;
  working_capital: Amount;
  equipment: {
    unit_id: string | null;
    label: string;
    method: string;
    basis: "purchased" | "installed" | "bare_erected" | "plant_addition";
    native: Amount;
    purchased: Amount;
    installed: Amount;
  }[];
  expenses: {
    id: string;
    label: string;
    kind:
      | "electricity"
      | "steam"
      | "cooling_water"
      | "fuel"
      | "feedstock"
      | "fixed_om"
      | "package_fixed"
      | "package_variable";
    annual_quantity: Amount;
    annual_cost: Amount;
  }[];
  cash_flows: { year: number; cash: Amount }[];
};
export type Driver = { kind: "assumption" | "spec"; path: string };
export type Dist =
  | { kind: "uniform"; low: number; high: number }
  | { kind: "triangular"; low: number; mode: number; high: number }
  | { kind: "normal"; mean: number; std: number };
export type Point = {
  index: number;
  values: number[];
  status: "ok" | "failed" | "undefined" | "not_run";
  result: Amount;
  diagnostic: Diagnostic | null;
};
export type Study = {
  rev: number;
  state_seq: number;
  metric: Kpi;
  mode: "algebraic" | "resolve";
  drivers: Driver[];
  base_values: number[];
  base: Evaluation;
  counts: {
    requested: number;
    ok: number;
    failed: number;
    undefined: number;
    not_run: number;
  };
  points: Point[];
};
export type Sensitivity = Study;
export type Tornado = Study & {
  rows: {
    driver_index: number;
    low_index: number;
    high_index: number;
    swing: number | null;
  }[];
};
export type MonteCarlo = Study & {
  seed: number;
  stats: {
    p10: number;
    p50: number;
    p90: number;
    mean: number;
    std: number;
  } | null;
  histogram: { left: number; right: number; count: number }[];
};
export type Save = { expected_rev: number; costing: CostingSpec | null };
export type Requests = {
  packages: undefined;
  evaluate: Run;
  save: Save;
  sensitivity: Run & { metric: Kpi; driver: Driver; values: number[] };
  tornado: Run & {
    metric: Kpi;
    factors: { driver: Driver; low: number; high: number }[];
  };
  "monte-carlo": Run & {
    metric: Kpi;
    seed: number;
    samples: number;
    bins: number;
    inputs: { driver: Driver; distribution: Dist }[];
  };
};
type Responses = {
  packages: Packages;
  evaluate: Evaluation;
  save: Pick<Packages, "rev" | "state_seq" | "costing">;
  sensitivity: Sensitivity;
  tornado: Tornado;
  "monte-carlo": MonteCarlo;
};
export class CostError extends Error {
  constructor(
    public status: number,
    public error: { code: string; message: string; field: string | null },
  ) {
    super(error.message);
  }
}
export async function costing<K extends keyof Requests>(
  key: K,
  input: Requests[K],
  signal: AbortSignal,
): Promise<Responses[K]> {
  const fallback = {
    code: "unavailable",
    message: "Economics is unavailable. Try again.",
    field: null,
  };
  let status = 0;
  try {
    const token = sessionToken();
    const response = await fetch("/api/costing/" + key, {
      signal,
      method: key === "packages" ? "GET" : "POST",
      headers: {
        ...(token ? { Authorization: "Bearer " + token } : {}),
        "Content-Type": "application/json",
      },
      body: JSON.stringify(input),
    });
    status = response.status;
    const data = await response.json();
    signal.throwIfAborted();
    if (!response.ok)
      throw new CostError(
        status,
        typeof data?.error?.message === "string"
          ? { ...fallback, ...data.error }
          : fallback,
      );
    return data;
  } catch (e) {
    signal.throwIfAborted();
    throw e instanceof CostError ? e : new CostError(status, fallback);
  }
}
