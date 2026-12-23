import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { ModelProjection, StudioManifest } from "../../api/contracts";
import { api } from "../../api/http";
import SpecFlipPanel from "../../panels/SpecFlipPanel";
import VariableInspector from "../../panels/VariableInspector";
import SummaryReport from "../../panels/workspace/SummaryReport";
import { ContinuationDialog } from "../../shell/ContinuationDialog";
import {
  initialState,
  setStudio,
  type UnitSystem,
} from "../../state/studioStore";
import { valueSystem } from "../../utils/specs";
import { formatQuantity } from "../../utils/unitSystem";

const fixed = (name: string, value: number, units: string) => ({
  name,
  value,
  units,
  fixed: true,
});
const equipment = [
  fixed("fs.Feed1.properties[0.0].temperature", 298.15, "K"),
  fixed("fs.Feed1.properties[0.0].pressure", 200000, "Pa"),
  fixed("fs.Feed1.properties[0.0].flow_mol", 27.7778, "mol/s"),
  fixed("fs.Feed1.properties[0.0].mole_frac_comp[H2O]", 1, "dimensionless"),
  fixed("fs.Heater1.control_volume.heat[0.0]", 200000, "W"),
];
const custom = fixed("fs.CustomHeater.temperature", 350, "K");
const constants = [
  fixed("fs.water_liq.H2O.pressure_sat_comp_coeff_A", 8.07131, "dimensionless"),
  fixed("fs.water_liq.H2O.pressure_sat_comp_coeff_B", 1687.537, "K"),
  fixed("fs.water_liq.H2O.pressure_sat_comp_coeff_C", 230.17, "K"),
  fixed("fs.water_liq.H2O.dens_mol_liq_comp_coeff_3", 647.13, "K"),
  fixed("fs.water_liq.H2O.temperature_crit", 647.096, "K"),
  fixed("fs.bt_pkg.benzene.temperature_crit", 562.2, "K"),
  fixed("fs.custom_eos.binary_tau", 412.5, "K"),
  fixed("fs.custom_eos.NRTL_b[water,ethanol]", 0, "K"),
  fixed("fs.custom_eos.UNIQUAC_b[water,ethanol]", -55.2, "K"),
  fixed("fs.activity_coeff.water.temperature_crit", 647.1, "K"),
  fixed("fs.hda_rxn.reaction_R1.arrhenius_const", 6.3e10, "1/s"),
];
const projection: ModelProjection = {
  rev: 1,
  state_seq: 1,
  dof: 0,
  struct_hash: "abc",
  topology: {
    units: { Feed1: { type_id: "Feed" }, Heater1: { type_id: "Heater" } },
  },
  variables: [
    ...constants,
    ...equipment,
    custom,
    fixed("ECON.interest_rate", 0.08, "dimensionless"),
  ],
};
const pkg = (name: string) => ({
  name,
  type_id: "GenericParameterBlock",
  components: [],
  phases: [],
});
const manifest = {
  rev: 1,
  struct_hash: "abc",
  units: [
    { name: "Feed1", type_id: "Feed" },
    { name: "Heater1", type_id: "Heater" },
  ],
  property_packages: ["water_liq", "bt_pkg", "custom_eos", "activity_coeff"].map(pkg),
  reaction_packages: [
    { name: "hda_rxn", type_id: "rxn", property_package: "bt_pkg" },
  ],
} as StudioManifest;

const writeText = vi.fn();
beforeEach(() => {
  writeText.mockReset().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  setStudio({ ...initialState, projection, manifest, rev: 1 }, true);
});
afterEach(() => {
  cleanup();
  setStudio(initialState, true);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const leaked =
  /Coeff|NRTL|UNIQUAC|-273|Critical|Crit\b|Arrhenius|Tau|Water Liq|1414\.4|-42\.98|1687|230\.17|374\.|289\./i;

function rows() {
  const heading = screen.getByRole("heading", {
    name: "Active Specifications",
  });
  return Array.from(
    heading.nextElementSibling!.querySelectorAll("tr"),
    (tr) => [...tr.children].map((c) => c.textContent),
  );
}
async function copied() {
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Copy Report" }));
  });
  return writeText.mock.lastCall![0] as string;
}

it("lists equipment specifications only, on screen and when copied", async () => {
  render(<SummaryReport />);
  expect(rows()).toEqual([
    ["Feed 1 · Temperature", "25 °C"],
    ["Feed 1 · Pressure", "2.0 bar"],
    ["Feed 1 · Molar Flow", "100 kmol/h"],
    ["Feed 1 · H₂O Mole Fraction", "1"],
    ["Heater 1 · Heat Duty", "200 kW"],
    ["Custom Heater · Temperature", "76.85 °C"],
    ["Interest Rate", "0.08"],
  ]);
  const text = await copied();
  expect(text).toContain("25 °C");
  expect(text).toContain("200 kW");
  expect(text).toContain("Custom Heater");
  expect(text).not.toMatch(leaked);
});

it("converts real temperatures to the field system", () => {
  setStudio({ unitSystem: "Field" });
  render(<SummaryReport />);
  expect(rows()[0]).toEqual(["Feed 1 · Temperature", "77 °F"]);
});

it("trusts only known equipment until the package list arrives", async () => {
  setStudio({ manifest: null });
  render(<SummaryReport />);
  const names = rows().map(([name]) => name);
  expect(names).toHaveLength(equipment.length + 1);
  expect(names).toContain("Interest Rate");
  expect(await copied()).not.toMatch(leaked);
});

it("offers only process specifications for a continuation", () => {
  const options = () =>
    within(screen.getByRole("dialog"))
      .queryAllByRole<HTMLOptionElement>("option")
      .map((o) => o.value);
  render(<ContinuationDialog onClose={() => {}} />);
  expect(options()).toHaveLength(equipment.length + 2);
  expect(options().join()).not.toMatch(/water_liq|bt_pkg|custom_eos|activity_coeff|hda_rxn/);
  cleanup();
  // Without any, it must not fall back to the package constants.
  setStudio({ projection: { ...projection, variables: constants } });
  render(<ContinuationDialog onClose={() => {}} />);
  expect(options()).toEqual([]);
});

it("keeps package constants in the expert inspector, in kelvin", async () => {
  vi.spyOn(api, "inspect").mockResolvedValue({
    total: projection.variables!.length,
    projection,
  });
  const { container } = render(<VariableInspector />);
  await screen.findAllByText("1687.5 K");
  const entry = (name: string) =>
    [...container.querySelectorAll("summary")].find((el) =>
      el.textContent!.includes(name),
    )!.textContent;
  expect(container.querySelectorAll("details")).toHaveLength(
    projection.variables!.length,
  );
  expect(container.textContent).toContain("230.17 K");
  expect(container.textContent).toContain("647.13 K");
  expect(container.textContent).not.toMatch(/1414\.4|-42\.98|-273|139\.35/);
  // Interaction parameters are differences whatever their name.
  const value = (name: string) => {
    const i = projection.variables!.findIndex((v) => v.name === name);
    return container
      .querySelectorAll("details")
      [i].querySelector(".var-value")!.textContent;
  };
  expect(value("fs.custom_eos.binary_tau")).toBe("412.5 K");
  expect(value("fs.custom_eos.NRTL_b[water,ethanol]")).toBe("0 K");
  expect(value("fs.custom_eos.UNIQUAC_b[water,ethanol]")).toBe("-55.2 K");
  expect(value("fs.activity_coeff.water.temperature_crit")).toBe(
    "373.95 °C · 647.1 K",
  );
  // A critical temperature is a real temperature.
  expect(entry("Water Liq")).toBeTruthy();
  expect(container.textContent).toContain("373.95 °C · 647.1 K");
  expect(entry("Feed 1 · Temperature")).toContain("25 °C · 298.15 K");
});

it("edits a coefficient in its own unit", () => {
  setStudio({ projection: { ...projection, variables: constants } });
  render(<SpecFlipPanel />);
  fireEvent.click(screen.getByLabelText("Show advanced / internal variables"));
  const values = screen
    .getAllByLabelText<HTMLInputElement>("Value")
    .map((i) => i.value);
  expect(values[1]).toBe("1687.54");
  expect(values[4]).toBe("373.946");
  // binary_tau, NRTL_b, UNIQUAC_b, then a real temperature.
  expect(values.slice(6, 10)).toEqual(["412.5", "0", "-55.2", "373.95"]);
});

it.each<[string, UnitSystem, string]>([
  ["fs.F.properties[0.0].temperature", "Metric", "25 °C"],
  ["fs.F.properties[0.0].temperature", "Field", "77 °F"],
  ["fs.pkg.H2O.temperature_crit", "Metric", "25 °C"],
  ["fs.HX.T_in", "Metric", "25 °C"],
  ["fs.HX.T_out[0]", "Metric", "25 °C"],
  ["T", "Metric", "25 °C"],
  ["fs.HX.deltaT[0]", "Metric", "298.15 K"],
  ["fs.HX.deltaT_in", "Field", "298.15 K"],
  ["fs.HX.delta_temperature_in[0.0]", "Metric", "298.15 K"],
  ["fs.pkg.H2O.pressure_sat_comp_coeff_B", "Field", "298.15 K"],
  ["fs.pkg.coeff_tau", "Metric", "298.15 K"],
  // Only the variable's own name counts, not its package or its index.
  ["fs.activity_coeff.water.temperature_crit", "Metric", "25 °C"],
  ["fs.F.temperature[a.coeff_b]", "Metric", "25 °C"],
  ["fs.F.coeff_b[a.temperature]", "Metric", "298.15 K"],
])("shows %s in %s", (name, system, text) => {
  expect(formatQuantity(298.15, "K", valueSystem(name, "K", system))).toBe(
    text,
  );
});

it.each<[string, string]>([
  ["fs.custom_eos.NRTL_b[water,ethanol]", "298.15 K"],
  ["fs.custom_eos.UNIQUAC_b[water,ethanol]", "298.15 K"],
  ["fs.custom_eos.binary_tau", "298.15 K"],
  ["fs.custom_eos.deltaT_ref", "298.15 K"],
  ["fs.custom_eos.temperature_ref", "25 °C"],
  ["fs.custom_eos.T_ref", "25 °C"],
  ["fs.custom_eos.Tc", "298.15 K"],
  // The same name on equipment is an ordinary temperature.
  ["fs.Heater1.binary_tau", "25 °C"],
])("reads the package parameter %s as %s", (name, text) => {
  const system = valueSystem(name, "K", "Metric", manifest, projection);
  expect(formatQuantity(298.15, "K", system)).toBe(text);
});
