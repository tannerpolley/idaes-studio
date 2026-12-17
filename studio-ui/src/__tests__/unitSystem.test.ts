import { expect, it } from "vitest";
import {
  displayUnit,
  formatQuantity,
  fromDisplay,
  toDisplay,
  unitChoices,
} from "../utils/unitSystem";
import {
  measurement,
  formatStreamName,
  componentLabel,
  packageLabel,
  eosLabel,
  toolLabel,
} from "../utils/engineeringFormat";

it.each([
  ["Pa", "bar", "psia"],
  ["K", "°C", "°F"],
  ["W", "kW", "BTU/h"],
  ["mol/s", "kmol/h", "lbmol/h"],
  ["kg/s", "kg/h", "lb/h"],
  ["m**3/s", "m³/h", "ft³/h"],
  ["J/mol", "kJ/kmol", "BTU/lbmol"],
  ["m**2", "m²", "ft²"],
  ["m", "m", "ft"],
  ["kg/m**3", "kg/m³", "lb/ft³"],
])("round trips %s in each system", (raw, metric, field) => {
  for (const system of ["SI", "Metric", "Field"] as const) {
    const unit = displayUnit(raw, system);
    expect(unit).toBe(
      {
        SI: raw.replace("**2", "²").replace("**3", "³"),
        Metric: metric,
        Field: field,
      }[system],
    );
    const value = 298.15;
    expect(
      Math.abs(
        fromDisplay(toDisplay(value, raw, system), unit, raw) / value - 1,
      ),
    ).toBeLessThan(1e-9);
  }
});
it("formats quantities and retains legacy defaults", () => {
  expect(formatQuantity(101325, "Pa", "Field")).toBe("14.696 psia");
  expect(formatQuantity(298.15, "K", "Metric")).toBe("25 °C");
  expect(formatQuantity(273.15, "K", "Field")).toBe("32 °F");
  expect(displayUnit("kg*m**2/mol/s**2", "Field")).toBe("BTU/lbmol");
  expect(displayUnit("kg*m**2/mol/s**2", "Metric")).toBe("kJ/kmol");
  expect(unitChoices("Pa", "Metric")).toEqual(["bar", "kPa", "Pa", "atm"]);
  expect(measurement(5000, "kg*m**2/s**3")).toBe("5 kW");
  expect(measurement(354, "K")).toBe("354 K");
  expect(measurement(200000, "Pa")).toBe("2.0 bar");
});
it("uses engineering names", () => {
  expect(["gas", "hda_vle", "bt_vapor", "hda_rxn"].map(packageLabel)).toEqual([
    "Gas",
    "HDA Vapor–Liquid",
    "Benzene–Toluene Vapor",
    "HDA Reactions",
  ]);
  expect(formatStreamName("cooler_1_in")).toBe("Cooler 1 Inlet");
  expect(formatStreamName("cooler_1_out")).toBe("Cooler 1 Outlet");
  expect(componentLabel("H2")).toBe("H₂");
  expect(eosLabel("soave_redlich_kwong")).toBe("Soave–Redlich–Kwong");
  expect(toolLabel("apply_flowsheet_patch")).toBe("Edit Flowsheet");
});
