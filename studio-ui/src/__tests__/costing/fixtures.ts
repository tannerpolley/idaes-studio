import type {
  Packages,
  Amount,
  Evaluation,
  Point,
  Study,
  MonteCarlo,
} from "../../api/costing";
import { preset } from "../../panels/costing/Editor";
export const data: Packages = {
  rev: 7,
  state_seq: 3,
  costing: null,
  indices: [{ year: 2018, cepci: 603.1 }],
  packages: [
    {
      id: "idaes_sslw",
      available: true,
      version: "2.15",
      reason: null,
      base_year: 2018,
      methods: [
        {
          id: "cost_fired_heater",
          label: "Fired heater",
          unit_ids: ["H101"],
          kwargs: [
            {
              name: "integer",
              kind: "boolean",
              label: "Integer count",
              required: false,
              choices: [],
              default: true,
            },
          ],
        },
      ],
    },
    {
      id: "watertap",
      available: false,
      version: null,
      reason: "WaterTAP is not installed",
      base_year: null,
      methods: [],
    },
  ],
  targets: [
    {
      target: "BENZ.inlet.flow_mol_comp[0,benzene]",
      label: "Benzene product",
      unit_id: "BENZ",
      units: "mol/s",
      fixed: false,
      value: 0.52,
      can_sweep: false,
    },
    {
      target: "T_FEED.properties[0].temperature",
      label: "Feed temperature",
      unit_id: "T_FEED",
      units: "K",
      fixed: true,
      value: 300,
      can_sweep: true,
    },
  ],
};
export const draft = preset(data);
draft.product.target = data.targets[0].target;
draft.units.H101 = {
  method: "cost_fired_heater",
  kwargs: { integer: false },
  provenance: "illustrative",
};
data.costing = draft;
export const amount = (
  value: number | null,
  units = "USD_2018",
  reason: string | null = null,
): Amount => ({ value, units, reason, provenance: ["illustrative"] });
export const evaluation: Evaluation = {
  rev: 7,
  state_seq: 3,
  costing: draft,
  status: "ok",
  diagnostics: [],
  warnings: ["Cooling water excluded"],
  kpis: {
    total_capex: amount(100),
    annual_opex: amount(20, "USD_2018/year"),
    annualized_capex: amount(10, "USD_2018/year"),
    levelized_cost: amount(13, "USD_2018/mol"),
    npv: amount(null, "USD_2018", "Sale price missing"),
    irr: amount(null, "fraction", "No sign change"),
  },
  production: amount(10, "mol/year"),
  working_capital: amount(0),
  equipment: [
    {
      unit_id: "H101",
      method: "cost_fired_heater",
      label: "Fired heater",
      basis: "installed",
      native: amount(100),
      installed: amount(100),
      purchased: amount(null, "USD_2018", "Purchase cost unavailable"),
    },
  ],
  expenses: [
    {
      id: "power",
      label: "Power",
      kind: "electricity",
      annual_quantity: amount(20, "kWh/year"),
      annual_cost: amount(20, "USD_2018/year"),
    },
  ],
  cash_flows: [],
};
export const points: Point[] = [1, 2, null, 4, 5].map((v, index) => ({
  index,
  values: [index],
  result: amount(v, "USD_2018/mol"),
  status: v ? "ok" : "failed",
  diagnostic: v
    ? null
    : {
        stage: "solve",
        code: "failed",
        message: "Pressure limit exceeded",
        worst_equation: null,
        max_scaled_residual: 0.1,
        bound_violations: 1,
      },
}));
export const study: Study = {
  rev: 7,
  state_seq: 3,
  base: evaluation,
  drivers: [{ kind: "assumption", path: "finance.fixed_om_fraction" }],
  base_values: [0.03],
  counts: { requested: 5, ok: 4, failed: 1, undefined: 0, not_run: 0 },
  points,
  mode: "algebraic",
  metric: "levelized_cost",
};
export const monte: MonteCarlo = {
  ...study,
  seed: 42,
  stats: { p10: 1.3, p50: 3, p90: 4.7, mean: 3, std: Math.sqrt(2.5) },
  histogram: [
    { left: 1, right: 3, count: 2 },
    { left: 3, right: 5, count: 2 },
  ],
};
