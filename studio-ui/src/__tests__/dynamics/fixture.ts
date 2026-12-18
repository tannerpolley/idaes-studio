import type { Config, DynamicSpec, Run, Step } from "../../api/dynamics";
const source = { rev: 1, state_seq: 2, struct_hash: "tank" };
export const step: Step = {
  type: "step",
  target: { unit: "tank", variable: "inlet.temperature" },
  start: 20,
  change: { value: 2, units: "K" },
};
export const spec: DynamicSpec = {
  t_start: 0,
  initial_time: 0,
  t_end: 200,
  time_units: "s",
  discretization: {
    method: "dae.finite_difference",
    scheme: "BACKWARD",
    nfe: 100,
  },
  holdups: [
    { unit: "tank", phase: "Liq", volume: { value: 0.02, units: "m**3" } },
  ],
  disturbances: [step],
  controllers: [
    {
      id: "pid",
      controller_type: "PID",
      cv: { unit: "tank", variable: "outlet.temperature" },
      mv: { unit: "tank", variable: "heat_duty" },
      setpoint: { value: 308.15, units: "K" },
      gain_p: { value: 10000, units: "W/K" },
      gain_i: { value: 500, units: "W/(K*s)" },
      gain_d: { value: 5000, units: "W*s/K" },
      mv_bounds: { lower: 0, upper: 50000, units: "W" },
      antiwindup: "BACK_CALCULATION",
      gain_b: { value: 0.2, units: "s**-1" },
    },
  ],
};
export const config: Config = {
  ...source,
  dynamic: spec,
  units: ["tank"],
  template_yaml: "mode: simulate",
};
export const run: Run = {
  ...source,
  run_id: "one",
  snapshot: null,
  dynamic: spec,
  status: "running",
  stage: "initialize",
  seed: null,
  time: [0, 20, 40, 60],
  series: [
    {
      id: "pid.cv",
      label: "Outlet Temperature",
      unit: "tank",
      kind: "cv",
      controller_id: "pid",
      units: "K",
      values: [308.15, 308.15, 308.6, 308.2],
      setpoint: 308.15,
      lower: null,
      upper: null,
    },
    {
      id: "pid.mv",
      label: "Heat Duty",
      unit: "tank",
      kind: "mv",
      controller_id: "pid",
      units: "W",
      values: [25000, 25000, 15000, 18000],
      setpoint: null,
      lower: 0,
      upper: 50000,
    },
  ],
  metrics: [],
  checks: null,
  elapsed_s: 2,
  error: null,
};
