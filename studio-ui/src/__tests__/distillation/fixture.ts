import type { Profile, FugEstimate } from "../../api/distillation";
const distillate = {
  flow_mol_s: 19.1,
  mole_frac: { benzene: 0.886585, toluene: 0.113415 },
  recovery: { benzene: 0.84669, toluene: 0.10831 },
};
const bottoms = {
  flow_mol_s: 20.9,
  mole_frac: { benzene: 0.146711, toluene: 0.853289 },
  recovery: { benzene: 0.15331, toluene: 0.89169 },
};
export const profile: Profile = {
  rev: 3,
  state_seq: 7,
  status: "converged",
  warnings: [],
  column: {
    unit_id: "column",
    components: ["benzene", "toluene"],
    number_of_trays: 10,
    feed_tray_location: 5,
    condenser_type: "totalCondenser",
    temperature_spec: "atBubblePoint",
    has_pressure_change: false,
    has_heat_transfer: false,
    has_liquid_side_draw: false,
    has_vapor_side_draw: false,
    fug_available: true,
    fug_unavailable_reason: null,
  },
  // Reference endpoints with synthetic intermediate points for plotting tests.
  stages: Array.from({ length: 12 }, (_, i) => {
    const x = 0.886585 - ((0.886585 - 0.146711) * i) / 11,
      y = (2.47178 * x) / (1 + 1.47178 * x);
    return {
      stage_index: i + 1,
      idaes_tray_index: i === 0 || i === 11 ? null : i,
      role:
        i === 0
          ? "condenser"
          : i === 11
            ? "reboiler"
            : i === 5
              ? "feed"
              : i < 5
                ? "rectification"
                : "stripping",
      temperature_K: i === 11 ? 377.317 : 355.52 + (21.797 * i) / 11,
      pressure_Pa: 101325,
      x: { benzene: x, toluene: 1 - x },
      y: { benzene: i ? y : null, toluene: i ? 1 - y : null },
      k_values: {
        benzene: i ? y / x : null,
        toluene: i ? (1 - y) / (1 - x) : null,
      },
      liquid_flow_mol_s: i === 11 ? 20.9 : i < 5 ? 26.74 : 50.06,
      vapor_flow_mol_s: i === 0 ? 0 : i <= 5 ? 45.84 : 29.16,
      heat_duty_W: i === 0 ? -1451420 : i === 11 ? 918314 : null,
      pressure_drop_Pa: null,
    };
  }),
  summary: {
    reflux_ratio: 1.4,
    boilup_ratio: 1.3,
    condenser_duty_W: -1451420,
    reboiler_duty_W: 918314,
    distillate,
    bottoms,
    vapor_product: null,
    balances: {
      molar_residual_mol_s: 0,
      mass_residual_kg_s: -1.5e-10,
      energy_residual_W: 0.00388,
      component_residual_mol_s: { benzene: 1.07e-8, toluene: -1.07e-8 },
      relative_molar: 0,
      relative_mass: 4.4e-11,
      relative_energy: 1.77e-9,
      relative_component: { benzene: 5.34e-10, toluene: 5.34e-10 },
      passed: true,
    },
  },
};
export const estimate: FugEstimate = {
  rev: 3,
  state_seq: 7,
  unit_id: "column",
  light_key: "benzene",
  heavy_key: "toluene",
  q: 0.583114,
  q_source: "flash",
  equilibrium_temperature_K: 368,
  equilibrium_pressure_Pa: 101325,
  relative_volatility: { benzene: 2.47178, toluene: 1 },
  n_min: 4.218,
  r_min: 1.15721,
  theta: 1.54525,
  reflux_ratio: 1.4,
  n_equilibrium: 10.66,
  recommended_trays: 10,
  recommended_feed_tray: 5,
  distillate,
  bottoms,
  warnings: [],
};
