import { expect, it } from "vitest";
import { catalogName, groupCatalog, categories } from "../utils/catalogNames";
import type { CatalogEntry } from "../api/contracts";
it.each([
  ["Feed", "Feed Stream"],
  ["Mixer", "Stream Mixer"],
  ["Separator", "Flow Splitter"],
  ["H2Membrane", "Hydrogen Recovery Membrane"],
  ["HeatExchanger", "Shell-and-Tube Heat Exchanger"],
  ["HeatExchanger1D", "1D Counter-Current Heat Exchanger"],
  ["HeatExchangerNTU", "NTU Heat Exchanger"],
  ["CSTR", "Continuous Stirred-Tank Reactor"],
  ["PFR", "Plug Flow Reactor"],
  ["GibbsReactor", "Gibbs Free Energy Reactor"],
  ["MSContactor", "Multi-Stage Contactor"],
  ["HelmTurbineStage", "Steam Turbine Stage"],
  ["HelmTurbineOutletStage", "Turbine Outlet Stage"],
  ["SoecDesign", "Water Electrolysis Cell"],
  ["CustomFWH1D", "Custom Feedwater Heater 1D"],
  ["DynamicSOFC", "Dynamic Solid Oxide Fuel Cell"],
  ["NewPSAColumn", "New Pressure Swing Adsorption Column"],
  ["New_TSA_0D", "New Temperature Swing Adsorption 0D"],
  ["OtherParameterBlock", "Other Properties"],
  ["NewHX", "New Heat Exchanger"],
])("humanizes %s", (raw, name) =>
  expect(catalogName("idaes.models.unit_models:" + raw)).toBe(name),
);
it("groups all models once, retains API identities and searches display names", () => {
  const items: CatalogEntry[] = [
    "Feed",
    "Separator",
    "Flash",
    "Heater",
    "CSTR",
    "Pump",
    "TrayColumn",
    "UnknownUnit",
    "GenericParameterBlock",
    "GenericReactionParameterBlock",
  ].map((name, i) => ({
    name,
    type_id: "idaes.models:" + name,
    kind: i === 8 ? "property" : i === 9 ? "reaction" : "unit",
  }));
  const groups = groupCatalog(items.reverse());
  expect(groups.map(([title]) => title)).toEqual(categories);
  expect(groups.flatMap(([, entries]) => entries)).toHaveLength(10);
  expect(groups.at(-1)?.[1]).toHaveLength(2);
  expect(groupCatalog(items, "stirred-tank")).toEqual([
    ["Reactors", [items.find((i) => i.name === "CSTR")]],
  ]);
  for (const item of items)
    expect(catalogName(item.type_id)).not.toMatch(/idaes|_|[a-z][A-Z]/);
});
