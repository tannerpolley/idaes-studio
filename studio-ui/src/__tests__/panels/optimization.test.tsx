import { afterEach, beforeEach, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import {
  initialState,
  setStudio,
  type StudioState,
} from "../../state/studioStore";
import panels from "../../panels";
import { LimitsDisplay } from "../../panels/OptimizationPanel";
import type { EquationInfo, ModelProjection } from "../../api/contracts";

const USD = "million USD/year";
const PA = "kg/m/s**2";
const PROFIT = 1.406292680504768;
const PRICE = 0.09834899846179249;
// The six decisions of the shipped HDA example at its retained optimum.
const decisions: [string, string, string | null, number, number, number][] = [
  [
    "H101.control_volume.properties_out[0].temperature",
    "fs.H101.control_volume.properties_out[0.0].temperature",
    "K",
    820,
    900,
    1000,
  ],
  [
    "F101.control_volume.properties_out[0].temperature",
    "fs.F101.control_volume.properties_out[0.0].temperature",
    "K",
    310,
    332.20561257087155,
    335,
  ],
  [
    "F101.deltaP[0]",
    "fs.F101.control_volume.deltaP[0.0]",
    PA,
    -350000,
    -50000.00005226105,
    -50000,
  ],
  ["MEM101.area", "fs.MEM101.area", "m**2", 2, 9.1608, 35],
  [
    "MEM101.permeate_state[0].pressure",
    "fs.MEM101.permeate_state[0.0].pressure",
    PA,
    50000,
    50000.0000505163,
    200000,
  ],
  [
    "S101.split_fraction[0,purge]",
    "fs.S101.split_fraction[0.0,purge]",
    null,
    0.18,
    0.18,
    0.5,
  ],
];
const row = (e: Partial<EquationInfo> & { name: string }): EquationInfo => ({
  active: true,
  ...e,
});
function hda(): ModelProjection {
  return {
    rev: 4,
    state_seq: 2,
    struct_hash: "abc",
    dof: 6,
    mode: "optimize",
    variables: decisions.map(([, name, units, lb, value, ub]) => ({
      name,
      units,
      lb,
      value,
      ub,
      fixed: false,
    })),
    equations: [
      row({
        name: "fs.purity_min",
        lb: 0.8,
        units: "dimensionless",
        dual: -1.8439875642341744e-9,
      }),
      row({ name: "fs.loss_max", ub: 0.25, units: "mol/s", dual: PRICE }),
    ],
    topology: {
      kpis: { objective: PROFIT },
      kpi_units: { objective: USD },
      equation_bodies: { "fs.purity_min": 0.80493, "fs.loss_max": 0.25 },
      decision_targets: Object.fromEntries(
        decisions.map(([spelling, name]) => [spelling, { name }]),
      ),
      optimization: {
        objective: {
          op: "set_objective",
          target: "ECON.profit_millions",
          sense: "maximize",
        },
        decisions: decisions.map(([spelling]) => spelling),
        inequalities: [
          {
            op: "add_inequality",
            name: "purity_min",
            target: "ECON.purity",
            sense: ">=",
            value: 0.8,
            units: null,
          },
          {
            op: "add_inequality",
            name: "loss_max",
            target: "ECON.h2_loss",
            sense: "<=",
            value: 0.25,
            units: "mol/s",
          },
        ],
      },
    },
  };
}
const converged: Partial<StudioState> = {
  rev: 4,
  stateSeq: 2,
  resultsRev: 4,
  solveStatus: "converged",
};
function show(model: ModelProjection, state: Partial<StudioState> = converged) {
  setStudio({ projection: model, ...state });
  const Panel = panels["Optimization"];
  return render(<Panel />).container;
}
const entry = (text: RegExp) => {
  const found = [...document.querySelectorAll(".entry")].filter((e) =>
    text.test(e.textContent ?? ""),
  );
  expect(found).toHaveLength(1);
  return found[0].textContent!.replace(/\s+/g, " ").trim();
};
const EXPLANATION = /approximate change in the objective/;

beforeEach(() => setStudio({ ...initialState }));
afterEach(cleanup);

it("shows the HDA objective with its unit and the full value on hover", () => {
  const page = show(hda());
  expect(page.textContent).toContain("Objective · 1.40629 " + USD);
  expect(screen.getByTitle(`${PROFIT} ${USD}`).textContent).toBe(
    "1.40629 " + USD,
  );
  expect(screen.getByText("Illustrative economics only")).toBeTruthy();
});
it("lists all six HDA decisions with bounds and units", () => {
  const page = show(hda());
  expect(page.textContent).not.toContain("Bounds unavailable");
  expect(entry(/Preheater/)).toContain("820 K ≤ 900 K ≤ 1000 K");
  expect(entry(/Flash · Outlet Temp/)).toContain("310 K ≤ 332.21 K ≤ 335 K");
  expect(entry(/Pressure Drop/)).toContain("-3.5 bar ≤ -0.5 bar ≤ -0.5 bar");
  expect(entry(/Membrane Area/)).toContain("2 m² ≤ 9.1608 m² ≤ 35 m²");
  expect(entry(/Permeate Pressure/)).toContain("0.5 bar ≤ 0.5 bar ≤ 2.0 bar");
  expect(entry(/Split Fraction/)).toContain("0.18 ≤ 0.18 ≤ 0.5");
});
it("gives the reason a decision has no variable", () => {
  const model = hda();
  model.topology!.decision_targets = {
    "H.gone": { reason: "missing" },
    "H.flow[*]": { reason: "ambiguous" },
    "H.outlet": { reason: "not_variable" },
  };
  (model.topology!.optimization as { decisions: string[] }).decisions = [
    "H.gone",
    "H.flow[*]",
    "H.outlet",
  ];
  show(model);
  expect(screen.getByText(/Gone · Not in the current model/)).toBeTruthy();
  expect(screen.getByText(/Matches more than one variable/)).toBeTruthy();
  expect(screen.getByText(/Outlet · Not a variable/)).toBeTruthy();
});
it("shows an ordinary project in its own units and never in USD", () => {
  const model = hda();
  const topology = model.topology!;
  Object.assign(topology, {
    kpis: { objective: 1234567.891 },
    kpi_units: { objective: "kg*m**2/s**3" },
  });
  Object.assign(topology.optimization as object, {
    objective: { target: "H.heat_duty[0]", sense: "minimize" },
  });
  const page = show(model);
  expect(page.textContent).toContain("Objective · 1234570 W");
  expect(screen.getByTitle("1234567.891 W")).toBeTruthy();
  expect(entry(/Hydrogen Loss/)).toContain("Shadow Price 0.09835 W per mol/s");
  expect(page.textContent).not.toMatch(/USD|Illustrative/);
});
it("says so when the objective has no declared unit", () => {
  const model = hda();
  model.topology!.kpi_units = { objective: null };
  const page = show(model);
  expect(page.textContent).toContain("Objective · 1.40629 · unit not declared");
  expect(entry(/Hydrogen Loss/)).toContain(
    "Shadow Price 0.09835 objective per mol/s",
  );
  expect(page.textContent).not.toContain("USD");
});
it("shows each limit once with its state, signed price and price units", () => {
  show(hda());
  expect(entry(/Hydrogen Loss/)).toBe(
    "Maximum Hydrogen Loss · Hydrogen Purge Loss [−∞, 0.25] mol/s " +
      "Active bound Shadow Price 0.09835 million USD/year per mol/s",
  );
  expect(entry(/Benzene Purity/)).toBe(
    "Minimum Benzene Purity · Benzene Purity [0.8, ∞] " +
      "· Not active Shadow Price -1.844e-9 million USD/year per unit",
  );
  expect(screen.getByTitle(`${PRICE} million USD/year per mol/s`)).toBeTruthy();
  expect(screen.getAllByText(EXPLANATION)).toHaveLength(1);
});
it("keeps a limit typed in kPa on the model's Pa basis, like its price", () => {
  const model = hda();
  model.equations = [
    row({ name: "fs.p_max", ub: 250000, units: PA, dual: 2.5e-6 }),
  ];
  model.topology!.equation_bodies = { "fs.p_max": 249999.9995 };
  (model.topology!.optimization as { inequalities: object[] }).inequalities = [
    {
      name: "p_max",
      target: "H.pressure",
      sense: "<=",
      value: 250,
      units: "kPa",
    },
  ];
  const page = show(model);
  const text = entry(/P Max/);
  expect(text).toContain("[−∞, 250000] Pa");
  expect(text).toContain("Shadow Price 0.0000025 million USD/year per Pa");
  expect(page.textContent).not.toMatch(/kPa|2\.5 bar/);
  // 0.5 mPa from a 250 kPa limit is solver precision, not an inactive limit.
  expect(text).not.toContain("Not active");
  expect(text).toContain("Near limit");
  expect(text).not.toContain("Active bound");
});
it("shows the value that exceeds a maximum in the limit's units", () => {
  const model = hda();
  Object.assign(model.topology!.equation_bodies as object, {
    "fs.loss_max": 0.5771162,
  });
  show(model);
  expect(entry(/Hydrogen Loss/)).toContain("Not met · now 0.577116 mol/s");
  expect(entry(/Hydrogen Loss/)).not.toMatch(/Not active|Active bound/);
});
it("shows a missed minimum on the model basis and excludes it from active limits", () => {
  const model = hda();
  model.equations = [row({ name: "fs.p_min", lb: 60000, units: PA })];
  model.topology!.equation_bodies = { "fs.p_min": 50000 };
  setStudio({ projection: model, ...converged });
  const { rerender } = render(<LimitsDisplay model={model} />);
  expect(entry(/P Min/)).toContain("Not met · now 50000 Pa");
  rerender(<LimitsDisplay model={model} activeOnly />);
  expect(screen.getByText("No active limits")).toBeTruthy();
});
it("offers only the reached limits, for the summary", () => {
  const model = hda();
  model.equations!.push(row({ name: "fs.p_max", ub: 250000, units: PA }));
  Object.assign(model.topology!.equation_bodies as object, {
    "fs.p_max": 249999.9995,
  });
  setStudio({ projection: model, ...converged });
  const { container } = render(<LimitsDisplay model={model} activeOnly />);
  expect(container.querySelectorAll(".entry")).toHaveLength(1);
  expect(entry(/Hydrogen Loss/)).toContain("Active bound");
});
it("lists saved limits that the simulation does not contain", () => {
  const model = hda();
  Object.assign(model, { mode: "simulate", dof: 0, equations: [] });
  Object.assign(model.topology!, { kpis: {}, kpi_units: {} });
  const page = show(model);
  expect(page.textContent).toContain("Hydrogen Purge Loss <= 0.25 mol/s");
  expect(screen.queryByText(EXPLANATION)).toBeNull();
});
const last = { rev: 4, kind: "optimize", iterations: 3, seconds: 1 };
it.each<[string, Partial<StudioState>, string, RegExp]>([
  [
    "edited",
    { ...converged, rev: 5 },
    "Out of date",
    /Results out of date: edited since last solve/,
  ],
  [
    "starting or reopened",
    { rev: 0, stateSeq: 0 },
    "Not solved",
    /Not solved:/,
  ],
  [
    "failed",
    {
      rev: 4,
      stateSeq: 2,
      solveStatus: "failed",
      lastSolve: { ...last, status: "failed" } as StudioState["lastSolve"],
    },
    "Not solved",
    /failed|did not converge/i,
  ],
  [
    "stopped",
    {
      rev: 4,
      stateSeq: 2,
      solveStatus: "cancelled",
      lastSolve: { ...last, status: "cancelled" } as StudioState["lastSolve"],
    },
    "Not solved",
    /Not solved:/,
  ],
  [
    "restored",
    {
      rev: 4,
      stateSeq: 2,
      restoredSnapshot: { name: "best", rev: 4, stateSeq: 2 },
    },
    "Snapshot (unverified)",
    /Restored snapshot/,
  ],
])("keeps %s numbers and labels them", (_, state, label, notice) => {
  const page = show(hda(), state);
  expect(page.querySelector(".results-note")?.textContent).toMatch(notice);
  expect(page.textContent).toContain("1.40629 " + USD);
  expect(entry(/Hydrogen Loss/)).toContain("Shadow Price 0.09835");
  expect(entry(/Membrane Area/)).toContain("9.1608 m²");
  // Beside the objective and beside the shadow prices.
  expect(screen.getAllByText(label)).toHaveLength(2);
  expect(screen.queryByText(EXPLANATION)).toBeNull();
});
it("adds no label to a converged optimum", () => {
  const page = show(hda());
  expect(page.querySelector(".results-note")).toBeNull();
  expect(page.textContent).not.toMatch(/Not solved|Out of date|unverified/);
});
