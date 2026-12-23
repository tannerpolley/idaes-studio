import {
  convert,
  packageLabel,
  unitName,
  label,
  measurement,
  isInternal,
  formatStreamName,
  formatUnitName,
  qualified,
  message,
} from "../utils/engineeringFormat";
import { expect, it } from "vitest";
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
  [
    "fs.feed.properties[0.0].flow_mass_phase_comp[Liq,H2O]",
    "Liquid H₂O Mass Flow",
  ],
  ["fs.RO.A_comp[0.0,H2O]", "H₂O Water Permeability"],
  ["fs.RO.B_comp[0.0,NaCl]", "NaCl Salt Permeability"],
  ["fs.RO.feed_side.velocity[0.0,0.0]", "Feed Side Inlet Velocity"],
  ["fs.RO.feed_side.velocity[0.0,1.0]", "Feed Side Outlet Velocity"],
  ["fs.RO.feed_side.velocity[0.0,0.5]", "Feed Side x = 0.5 Velocity"],
  [
    "fs.RO.feed_side.properties_interface[0.0,0.0].conc_mass_phase_comp[Liq,NaCl]",
    "Feed Side Interface Inlet Liquid NaCl Concentration",
  ],
  [
    "fs.RO.feed_side.properties_interface[0.0,1.0].conc_mass_phase_comp[Liq,NaCl]",
    "Feed Side Interface Outlet Liquid NaCl Concentration",
  ],
  ["fs.col.tray[3].heat_duty[0.0]", "Tray 3 Heat Duty"],
  ["fs.col.tray[4].heat_duty[0.0]", "Tray 4 Heat Duty"],
  ["fs.SX.aqueous[0.0,1].flow_vol", "Aqueous 1 Volumetric Flow"],
  ["fs.SX.aqueous[0.0,2].flow_vol", "Aqueous 2 Volumetric Flow"],
  ["fs.SX.aqueous[0.0,1].conc_mass_comp[Ce]", "Aqueous 1 Ce Concentration"],
  ["mass_frac_phase_comp[Liq,NaCl]", "Liquid NaCl Mass Fraction"],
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
it.each([
  ["T_FEED", "Toluene Feed"],
  ["H_FEED", "Hydrogen Feed"],
  ["TOL_BOT", "Toluene Bottoms"],
  ["BENZ", "Benzene Product"],
  ["FUEL", "Fuel Gas Purge"],
  ["M101", "Feed Mixer"],
  ["MEM101", "H₂ Membrane"],
  ["HX_MAIN", "Main Heat Exchanger"],
  ["COL_01", "Column 1"],
  ["FEED_1", "Feed 1"],
  ["unit_1", "Unit 1"],
  ["Mixer1", "Mixer 1"],
])("formats unit %s", (key, name) => expect(formatUnitName(key)).toBe(name));
it.each([
  ["a01", "Stream 1"],
  ["fs.a13", "Stream 13"],
  ["S1", "Stream 1"],
  ["s_feed", "Feed Stream"],
])("formats stream %s", (id, name) => expect(formatStreamName(id)).toBe(name));
it.each([
  ["loss_max", "Maximum Hydrogen Loss"],
  ["purity_min", "Minimum Benzene Purity"],
  ["rate_min", "Minimum Benzene Rate"],
  ["profit_vs_h2_loss", "Profit vs. Hydrogen Loss"],
  ["epsilon_constraint", "Trade-off Curve (Pareto)"],
  ["ECON.profit_millions", "Annual Profit"],
  [
    "fs.M101.H_FEED_state[0].temperature",
    "Feed Mixer · Hydrogen Feed Temperature",
  ],
  [
    "fs.MEM101.transport[0,hydrogen]",
    "H₂ Membrane · Hydrogen Membrane Transport",
  ],
  ["S101.split_fraction[0,purge]", "Purge Splitter · Purge Split Fraction"],
])("formats %s", (key, name) => expect(qualified(key)).toBe(name));
it("removes technical identifiers from event descriptions", () =>
  expect(message("MCP:client apply_flowsheet_patch T_FEED a01 set_spec")).toBe(
    "AI Assistant Flowsheet updated Toluene Feed Stream 1 Specification updated",
  ));

it("formats standalone unit and stream references in diagnostics", () => {
  expect(qualified("fs.a01")).toBe("Stream 1");
  expect(qualified("T_FEED")).toBe("Toluene Feed");
  expect(message("StoichiometricReactor custom.membrane:H2Membrane")).toBe(
    "Stoichiometric Reactor Hydrogen Recovery Membrane",
  );
  expect(
    message(
      "fs.Feed.properties[0.0].pressure is fixed at 200000000 Pa, above its upper limit of 100000000 Pa.",
    ),
  ).toBe(
    "Feed · Pressure is fixed at 200000000 Pa, above its upper limit of 100000000 Pa.",
  );
  expect(
    message(
      "fs.Feed.properties[0.0].enth_mol is fixed at -50000 J/mol, below its lower limit of 0 J/mol.",
    ),
  ).toBe(
    "Feed · Molar Enthalpy is fixed at -50000 J/mol, below its lower limit of 0 J/mol.",
  );
  expect(label("fixed_out_of_bounds")).toBe("Specification Outside Limits");
});

it("names mass-basis properties and preserves chemical formulas", () => {
  expect(label("flow_mass")).toBe("Mass Flow");
  expect(label("flow_mass_comp[H2O]")).toBe("H₂O Mass Flow");
  expect(label("flow_vol")).toBe("Volumetric Flow");
  expect(label("conc_mass_comp[NaCl]")).toBe("NaCl Concentration");
  expect(label("mass_frac_comp[NaCl]")).toBe("NaCl Mass Fraction");
  expect(label("enth_mass")).toBe("Specific Enthalpy");
  expect(unitName("kg*m**2/s**2/kg")).toBe("J/kg");
  expect(unitName("J/kg")).toBe("J/kg");
});
it("names water, power and minerals equipment and property packages", () => {
  expect(formatUnitName("fs.RO")).toBe("Reverse Osmosis");
  expect(formatUnitName("ERD")).toBe("Energy Recovery Device");
  expect(formatUnitName("P1")).toBe("Pump 1");
  expect(formatUnitName("fs.pump_1")).toBe("Pump 1");
  expect(formatUnitName("SX")).toBe("Solvent Extraction");
  for (const key of ["iapws", "fs.prop_water"])
    expect(packageLabel(key)).toBe("Steam Tables (IAPWS-95)");
  expect(packageLabel("btx")).toBe("BTX Ideal VLE");
  expect(packageLabel("flue_gas")).toBe("Flue Gas");
  expect(packageLabel("seawater")).toBe("Seawater Properties");
  expect(packageLabel("nacl")).toBe("NaCl Brine");
  expect(packageLabel("mcas")).toBe("Multi-Component Aqueous");
});
