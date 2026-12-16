import { expect, it } from "vitest";
import {
  convert,
  label,
  measurement,
  isInternal,
} from "../utils/engineeringFormat";
it.each([
  ["Pa", "bar", 800000, 8],
  ["Pa", "kPa", 800000, 800],
  ["Pa", "atm", 101325, 1],
  ["K", "°C", 298.15, 25],
  ["W", "kW", 1250, 1.25],
  ["W", "MW", 1e6, 1],
  ["mol/s", "kmol/h", 2, 7.2],
] as const)("converts %s to %s and back", (a, b, x, y) => {
  expect(convert(x, a, b)).toBeCloseTo(y, 9);
  expect(convert(y, b, a)).toBeCloseTo(x, 9);
});
it("formats SI units", () => {
  expect(measurement(800000, "kg/m/s**2")).toBe("8.0 bar");
  expect(measurement(5000, "kg*m**2/s**3")).toBe("5 kW");
  expect(measurement(10, "m**2")).toBe("10 m²");
});
it.each([
  ["fs.T_FEED.properties[0.0].flow_mol_comp[toluene]", "Toluene Molar Flow"],
  ["fs.M.permeate_state[0.0].pressure", "Permeate Pressure"],
  ["fs.H.control_volume.properties_out[0].temperature", "Outlet Temperature"],
  ["fs.S.split_fraction[0.0,purge]", "Purge Split Fraction"],
  ["ECON.h2_loss", "Hydrogen Purge Loss"],
  ["fs.C.work[0.0]", "Shaft Work"],
])("labels %s", (path, name) => expect(label(path)).toBe(name));
it("identifies package and internal properties", () => {
  for (const path of [
    "fs.gas.PR_kappa[H]",
    "fs.H.PR_a",
    "fs.liq.x",
    "fs.rxn.k",
    "fs.H._helper",
    "fs.H.phase_frac[Vap]",
  ])
    expect(isInternal(path)).toBe(true);
  expect(isInternal("fs.H.temperature")).toBe(false);
});
