import { afterEach, describe, expect, it, vi } from "vitest";
import type { ModelProjection, StudioManifest } from "../../api/contracts";
import { api } from "../../api/http";
import {
  addCatalogItem,
  clearCatalogDetailCache,
  deleteItems,
  parseSpecTargetsFromYaml,
} from "../../state/build";
import {
  initialState,
  setStudio,
  showError,
  useStudioStore,
} from "../../state/studioStore";

const baseModel: ModelProjection = {
  rev: 3,
  state_seq: 3,
  dof: 0,
  struct_hash: "abc",
  topology: {
    property_packages: { gas: { type_id: "GenericParameterBlock" } },
    reaction_packages: {
      hda_rxn: {
        type_id: "GenericReactionParameterBlock",
        config: { property_package: { $ref: "gas" } },
      },
    },
    units: {
      Feed1: { type_id: "idaes.models.unit_models.feed:Feed", ports: ["outlet"] },
      Heater2: {
        type_id: "idaes.models.unit_models.heater:Heater",
        ports: ["inlet", "outlet"],
      },
    },
    arcs: {
      s1: { source: "fs.Feed1.outlet", destination: "fs.Heater2.inlet" },
    },
    optimization: {
      decisions: ["Heater2.outlet.temperature[0]", "Feed1.temperature[0]"],
      inequalities: [
        {
          name: "heater_max",
          target: "fs.Heater2.heat_duty[0]",
          sense: "<=",
          value: 1e6,
        },
        {
          name: "feed_min",
          target: "Feed1.temperature[0]",
          sense: ">=",
          value: 300,
        },
      ],
    },
  },
};

const baseManifest: StudioManifest = {
  rev: 3,
  struct_hash: "abc",
  property_packages: [
    {
      name: "gas",
      type_id: "GenericParameterBlock",
      components: ["toluene"],
      phases: [],
      used_by: ["Feed1", "Heater2"],
    },
  ],
  reaction_packages: [
    {
      name: "hda_rxn",
      type_id: "GenericReactionParameterBlock",
      property_package: "gas",
    },
  ],
  units: [
    {
      name: "Heater2",
      type_id: "idaes.models.unit_models.heater:Heater",
      energy: [
        {
          id: "Heater2.heat_duty",
          unit: "Heater2",
          kind: "heat",
          target: "Heater2.heat_duty[0]",
          variable: "fs.Heater2.heat_duty[0]",
        },
      ],
    },
  ],
};

afterEach(() => {
  clearCatalogDetailCache();
  setStudio(initialState, true);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("parseSpecTargetsFromYaml", () => {
  it("extracts deduplicated spec targets from flow, block, and anchored YAML", () => {
    const yaml = `
version: 1
specs:
  - {target: 'T_FEED.temperature[0]', value: 510, units: K}
  - {target: &heater 'H101.control_volume.properties_out[0].temperature', value: 800, units: K}
  - {op: set_bounds, target: *heater, lb: 770, ub: 835, units: K}
  - op: set_spec
    target: fs.Heater2.heat_duty[0]
    value: 100
  - op: set_bounds
    target: Heater2.heat_duty[0]
    lb: 0
    ub: 500
optimization:
  decisions: []
`;
    expect(parseSpecTargetsFromYaml(yaml)).toEqual([
      "T_FEED.temperature[0]",
      "H101.control_volume.properties_out[0].temperature",
      "fs.Heater2.heat_duty[0]",
    ]);
  });
});

describe("deleteItems", () => {
  it("sends the full ordered batch for a unit with a stream, saved spec, decision, and inequality in one call", async () => {
    setStudio({
      projection: baseModel,
      manifest: baseManifest,
      rev: 3,
      stateSeq: 3,
      selectedUnitId: "Heater2",
    });

    const yaml = `
version: 1
specs:
  - {op: set_spec, target: 'fs.Heater2.heat_duty[0]', value: 150000}
  - {op: set_bounds, target: 'Heater2.heat_duty[0]', lb: 0, ub: 500000}
  - {op: set_spec, target: 'Feed1.temperature[0]', value: 300}
optimization:
  decisions: []
`;
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(JSON.stringify({ path: "flowsheet.yaml", content: yaml }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );

    const patchSpy = vi.spyOn(api, "patch").mockResolvedValue({
      ok: true,
      dry_run: false,
      rev: 4,
      state_seq: 4,
      struct_hash: "def",
      dof_after: 0,
    });
    vi.spyOn(api, "model").mockResolvedValue({
      ...baseModel,
      rev: 4,
      state_seq: 4,
    });

    await deleteItems(
      { units: ["Heater2"], arcs: [] },
      {
        positions: {
          Feed1: { x: 0, y: 0 },
          Heater2: { x: 200, y: 0 },
          energy__Heater2__heat_duty: { x: 200, y: 84 },
        },
        stream_routes: {
          s1: [
            { x: 0, y: 0 },
            { x: 200, y: 0 },
          ],
        },
      },
    );

    expect(patchSpy).toHaveBeenCalledTimes(1);
    expect(patchSpy).toHaveBeenCalledWith({
      expected_rev: 3,
      ops: [
        { op: "remove_spec", target: "fs.Heater2.heat_duty[0]" },
        { op: "remove_decision", target: "Heater2.outlet.temperature[0]" },
        { op: "remove_inequality", name: "heater_max" },
        { op: "remove_arc", name: "s1" },
        { op: "remove_unit", name: "Heater2" },
        {
          op: "update_canvas_layout",
          layout: {
            Feed1: { x: 0, y: 0 },
            stream_routes: {},
          },
        },
      ],
    });
    expect(useStudioStore.getState().selectedUnitId).toBeNull();
  });

  it("still sends remaining ops if reading flowsheet.yaml fails", async () => {
    setStudio({ projection: baseModel, manifest: baseManifest, rev: 3, stateSeq: 3 });
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("not found", { status: 404 })),
    );
    const patchSpy = vi.spyOn(api, "patch").mockResolvedValue({
      ok: true,
      dry_run: false,
      rev: 4,
      state_seq: 4,
      struct_hash: "def",
    });
    vi.spyOn(api, "model").mockResolvedValue({
      ...baseModel,
      rev: 4,
      state_seq: 4,
    });

    await deleteItems({ units: ["Heater2"] });

    expect(patchSpy).toHaveBeenCalledWith({
      expected_rev: 3,
      ops: [
        { op: "remove_decision", target: "Heater2.outlet.temperature[0]" },
        { op: "remove_inequality", name: "heater_max" },
        { op: "remove_arc", name: "s1" },
        { op: "remove_unit", name: "Heater2" },
      ],
    });
  });

  it("surfaces hooks.py refusal with plain explanation and Project Files action", async () => {
    setStudio({ projection: baseModel, manifest: baseManifest, rev: 3, stateSeq: 3 });
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("specs: []", { status: 200 })),
    );
    vi.spyOn(api, "patch").mockRejectedValue(
      new Error(
        `422 {"error":{"code":"BUILD_ERROR","message":"'FlowsheetBlockData' object has no attribute 'TOL_BOT'","details":{}}}`,
      ),
    );

    await expect(deleteItems({ units: ["TOL_BOT"] })).rejects.toThrow();
    try {
      await deleteItems({ units: ["TOL_BOT"] });
    } catch (err) {
      showError(err);
    }

    expect(useStudioStore.getState().error).toBe(
      "Toluene Bottoms is used by this project's own model code, so it can't be removed here",
    );
    expect(useStudioStore.getState().errorAction).toBe("files");
  });
});

describe("addCatalogItem", () => {
  it("fetches and caches catalog detail, attaches package config, optional layout, and selects the unit", async () => {
    setStudio({ projection: baseModel, manifest: baseManifest, rev: 3, stateSeq: 3 });

    const catalogSpy = vi.spyOn(api, "catalog").mockResolvedValue({
      total: 1,
      entries: [
        {
          type_id: "idaes.models.unit_models.heat_exchanger:HeatExchanger",
          kind: "unit",
          name: "HeatExchanger",
          config: { options: ["hot_side", "cold_side"] },
        },
      ],
    });
    const patchSpy = vi.spyOn(api, "patch").mockResolvedValue({
      ok: true,
      dry_run: false,
      rev: 4,
      state_seq: 4,
      struct_hash: "def",
    });
    vi.spyOn(api, "model").mockResolvedValue({
      ...baseModel,
      rev: 4,
      state_seq: 4,
    });

    const name1 = await addCatalogItem(
      {
        type_id: "idaes.models.unit_models.heat_exchanger:HeatExchanger",
        kind: "unit",
        name: "HeatExchanger",
      },
      { x: 120, y: 240 },
      { positions: { Feed1: { x: 0, y: 0 } } },
    );

    expect(name1).toBe("HeatExchanger1");
    expect(catalogSpy).toHaveBeenCalledTimes(1);
    expect(patchSpy).toHaveBeenCalledWith({
      expected_rev: 3,
      ops: [
        {
          op: "add_unit",
          name: "HeatExchanger1",
          type_id: "idaes.models.unit_models.heat_exchanger:HeatExchanger",
          config: {
            hot_side: { property_package: { $ref: "gas" } },
            cold_side: { property_package: { $ref: "gas" } },
          },
        },
        {
          op: "update_canvas_layout",
          layout: {
            Feed1: { x: 0, y: 0 },
            HeatExchanger1: { x: 120, y: 240 },
          },
        },
      ],
    });
    expect(useStudioStore.getState().selectedUnitId).toBe("HeatExchanger1");

    // Second placement reuses cached detail without re-fetching catalog.
    await addCatalogItem({
      type_id: "idaes.models.unit_models.heat_exchanger:HeatExchanger",
      kind: "unit",
      name: "HeatExchanger",
    });
    expect(catalogSpy).toHaveBeenCalledTimes(1);
  });

  it("throws a helpful thermodynamics error when no property package exists", async () => {
    setStudio({
      projection: {
        rev: 1,
        state_seq: 1,
        dof: 0,
        struct_hash: "empty",
        topology: { units: {}, arcs: {}, property_packages: {} },
      },
      manifest: { rev: 1, struct_hash: "empty", property_packages: [] },
      rev: 1,
      stateSeq: 1,
    });
    vi.spyOn(api, "catalog").mockResolvedValue({
      total: 1,
      entries: [
        {
          type_id: "idaes.models.unit_models.feed:Feed",
          kind: "unit",
          name: "Feed",
          config: { options: ["property_package"] },
        },
      ],
    });

    await expect(
      addCatalogItem({
        type_id: "idaes.models.unit_models.feed:Feed",
        kind: "unit",
        name: "Feed",
      }),
    ).rejects.toThrow("Add a property package to place equipment");
  });

  it("increments property and reaction package names across both manifest and topology", async () => {
    setStudio({
      projection: {
        rev: 3,
        state_seq: 3,
        dof: 0,
        struct_hash: "abc",
        topology: { units: {}, arcs: {} },
      },
      manifest: {
        rev: 3,
        struct_hash: "abc",
        property_packages: [
          {
            name: "BTXParameterBlock1",
            type_id: "idaes.models.properties.activity_coeff_models.BTX_activity_coeff_VLE:BTXParameterBlock",
            components: ["benzene", "toluene"],
            phases: [],
            used_by: [],
          },
        ],
        reaction_packages: [
          {
            name: "HDAReactionParameterBlock1",
            type_id: "idaes.models.properties.examples.reaction_base:HDAReactionParameterBlock",
            property_package: "BTXParameterBlock1",
          },
        ],
      },
      rev: 3,
      stateSeq: 3,
    });
    const patchSpy = vi.spyOn(api, "patch").mockResolvedValue({
      ok: true,
      dry_run: false,
      rev: 4,
      state_seq: 4,
      struct_hash: "def",
    });
    vi.spyOn(api, "model").mockResolvedValue({
      rev: 4,
      state_seq: 4,
      dof: 0,
      struct_hash: "def",
      topology: { units: {}, arcs: {} },
    });

    const propName = await addCatalogItem({
      type_id:
        "idaes.models.properties.activity_coeff_models.BTX_activity_coeff_VLE:BTXParameterBlock",
      kind: "property",
      name: "BTXParameterBlock",
    });
    expect(propName).toBe("BTXParameterBlock2");
    expect(patchSpy).toHaveBeenCalledWith({
      expected_rev: 3,
      ops: [
        {
          op: "add_property_package",
          name: "BTXParameterBlock2",
          type_id:
            "idaes.models.properties.activity_coeff_models.BTX_activity_coeff_VLE:BTXParameterBlock",
        },
      ],
    });

    const rxnName = await addCatalogItem({
      type_id:
        "idaes.models.properties.examples.reaction_base:HDAReactionParameterBlock",
      kind: "reaction",
      name: "HDAReactionParameterBlock",
    });
    expect(rxnName).toBe("HDAReactionParameterBlock2");
    expect(patchSpy).toHaveBeenLastCalledWith({
      expected_rev: 4,
      ops: [
        {
          op: "add_reaction_package",
          name: "HDAReactionParameterBlock2",
          type_id:
            "idaes.models.properties.examples.reaction_base:HDAReactionParameterBlock",
          config: { property_package: { $ref: "BTXParameterBlock1" } },
        },
      ],
    });
  });
});
