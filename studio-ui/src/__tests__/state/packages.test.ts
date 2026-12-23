import { describe, expect, it } from "vitest";
import type { CatalogEntry, StudioManifest } from "../../api/contracts";
import {
  defaultPropertyPackage,
  matchingReactionPackage,
  packageNeeds,
  packageNeedsSummary,
  unitConfig,
} from "../../utils/packages";

describe("packageNeeds and unitConfig", () => {
  it("returns the exact config for Feed, HeatExchanger, Translator, CSTR and GibbsReactor", () => {
    const feed: CatalogEntry = {
      type_id: "idaes.models.unit_models.feed:Feed",
      kind: "unit",
      name: "Feed",
      config: { options: ["dynamic", "property_package"] },
    };
    const hx: CatalogEntry = {
      type_id: "idaes.models.unit_models.heat_exchanger:HeatExchanger",
      kind: "unit",
      name: "HeatExchanger",
      config: { options: ["dynamic", "hot_side", "cold_side"] },
    };
    const translator: CatalogEntry = {
      type_id: "idaes.models.unit_models.translator:Translator",
      kind: "unit",
      name: "Translator",
      config: {
        options: ["inlet_property_package", "outlet_property_package"],
      },
    };
    const cstr: CatalogEntry = {
      type_id: "idaes.models.unit_models.cstr:CSTR",
      kind: "unit",
      name: "CSTR",
      config: { dry_build_error: "ConfigurationError: reaction_package required" },
    };
    const gibbs: CatalogEntry = {
      type_id: "idaes.models.unit_models.gibbs_reactor:GibbsReactor",
      kind: "unit",
      name: "GibbsReactor",
      config: { options: ["dynamic", "property_package", "inert_species"] },
    };

    const pkgs = { property: "gas", reaction: "hda_rxn" };

    expect(unitConfig(packageNeeds(feed), pkgs)).toEqual({
      property_package: { $ref: "gas" },
    });
    expect(unitConfig(packageNeeds(hx), pkgs)).toEqual({
      hot_side: { property_package: { $ref: "gas" } },
      cold_side: { property_package: { $ref: "gas" } },
    });
    expect(unitConfig(packageNeeds(translator), pkgs)).toEqual({
      inlet_property_package: { $ref: "gas" },
      outlet_property_package: { $ref: "gas" },
    });
    expect(unitConfig(packageNeeds(cstr), pkgs)).toEqual({
      property_package: { $ref: "gas" },
      reaction_package: { $ref: "hda_rxn" },
    });
    expect(unitConfig(packageNeeds(gibbs), pkgs)).toEqual({
      property_package: { $ref: "gas" },
    });
  });

  it("handles dry-build build_reaction_block errors, empty options, and package entries", () => {
    const customReactor: CatalogEntry = {
      type_id: "custom.rx:CustomReactor",
      kind: "unit",
      name: "CustomReactor",
      config: { dry_build_error: "AttributeError: build_reaction_block failed" },
    };
    expect(packageNeeds(customReactor)).toEqual({
      property: "single",
      reaction: true,
    });
    expect(packageNeedsSummary(packageNeeds(customReactor))).toBe(
      "Needs property and reaction packages",
    );

    const failedDryBuild: CatalogEntry = {
      type_id: "custom.u:MysteryUnit",
      kind: "unit",
      name: "MysteryUnit",
      config: { dry_build_error: "RuntimeError: missing config" },
    };
    expect(unitConfig(packageNeeds(failedDryBuild), { property: "gas" })).toEqual(
      { property_package: { $ref: "gas" } },
    );

    const rxnEntry: CatalogEntry = {
      type_id: "idaes.models.properties.modular_properties.base.generic_reaction:GenericReactionParameterBlock",
      kind: "reaction",
      name: "GenericReactionParameterBlock",
    };
    expect(unitConfig(packageNeeds(rxnEntry), { property: "gas" })).toEqual({
      property_package: { $ref: "gas" },
    });

    const propEntry: CatalogEntry = {
      type_id: "idaes.models.properties.modular_properties.base.generic_property:GenericParameterBlock",
      kind: "property",
      name: "GenericParameterBlock",
    };
    expect(packageNeeds(propEntry)).toEqual({
      property: "none",
      reaction: false,
    });
  });

  it("treats multi-side heat exchangers and condensers without dry-build options as two-side while keeping Heater single-side", () => {
    const pkgs = { property: "gas" };
    const twoSideEntries: CatalogEntry[] = [
      {
        type_id: "idaes.models.unit_models.heat_exchanger_1D:HeatExchanger1D",
        kind: "unit",
        name: "HeatExchanger1D",
        config: { dry_build_error: "ConfigurationError" },
      },
      {
        type_id: "idaes.models.unit_models.heat_exchanger_ntu:HeatExchangerNTU",
        kind: "unit",
        name: "HeatExchangerNTU",
        config: { options: [] },
      },
      {
        type_id: "idaes.models_extra.unit_models.plate_heat_exchanger:PlateHeatExchanger",
        kind: "unit",
        name: "PlateHeatExchanger",
      },
      {
        type_id: "idaes.models_extra.power_generation.unit_models.steamcondenser:NTUSteamCondenser",
        kind: "unit",
        name: "NTUSteamCondenser",
        config: {},
      },
    ];

    for (const entry of twoSideEntries) {
      expect(packageNeeds(entry)).toEqual({
        property: "sides",
        reaction: false,
      });
      expect(unitConfig(packageNeeds(entry), pkgs)).toEqual({
        hot_side: { property_package: { $ref: "gas" } },
        cold_side: { property_package: { $ref: "gas" } },
      });
    }

    const heater: CatalogEntry = {
      type_id: "idaes.models.unit_models.heater:Heater",
      kind: "unit",
      name: "Heater",
      config: {},
    };
    expect(packageNeeds(heater)).toEqual({
      property: "single",
      reaction: false,
    });
    expect(unitConfig(packageNeeds(heater), pkgs)).toEqual({
      property_package: { $ref: "gas" },
    });
  });

  it("selects default property package (only -> active -> most used) and matching reaction package", () => {
    const manifest: StudioManifest = {
      rev: 1,
      struct_hash: "h",
      property_packages: [
        { name: "bt_vle", type_id: "P", components: [], phases: [], used_by: ["F1"] },
        {
          name: "gas",
          type_id: "P",
          components: [],
          phases: [],
          used_by: ["T_FEED", "H101", "R101"],
        },
      ],
      reaction_packages: [
        { name: "other_rxn", type_id: "R", property_package: "bt_vle" },
        { name: "hda_rxn", type_id: "R", property_package: "gas" },
      ],
    };

    expect(defaultPropertyPackage(manifest, undefined, null)).toBe("gas");
    expect(defaultPropertyPackage(manifest, undefined, "bt_vle")).toBe("bt_vle");
    expect(defaultPropertyPackage(manifest, undefined, "missing")).toBe("gas");
    expect(matchingReactionPackage(manifest, undefined, "gas")).toBe("hda_rxn");
    expect(matchingReactionPackage(manifest, undefined, "bt_vle")).toBe(
      "other_rxn",
    );
    expect(matchingReactionPackage(manifest, undefined, "unknown")).toBeNull();
  });
});
