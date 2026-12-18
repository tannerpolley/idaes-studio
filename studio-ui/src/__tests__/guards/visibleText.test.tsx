import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import type { EdgeProps, NodeProps, ReactFlowProps } from "@xyflow/react";
import App from "../../App";
import type {
  BuildPlan,
  ModelProjection,
  PatchResult,
  StudioManifest,
} from "../../api/contracts";
import { api } from "../../api/http";
import * as ws from "../../api/ws";
import { EnergyEdge, type EnergyFlowEdge } from "../../canvas/EnergyEdge";
import { EnergyNode, type EnergyFlowNode } from "../../canvas/EnergyNode";
import { UnitNode, type UnitFlowNode } from "../../canvas/UnitNode";
import {
  centerTabs,
  initialState,
  menus,
  resultSections,
  ribbonTabs,
  rightTabs,
  setStudio,
} from "../../state/studioStore";

const BANNED =
  /\bMCP\b|\bJSON\b|\bAPI\b|\bschema\b|\bendpoint\b|\bpatch\b|\bop\b|fs\.|m\.dual|properties\[0|T_FEED|TOL_BOT|\ba0\d\b|idaes\.models|StoichiometricReactor|GenericParameterBlock|_unit\b/;

vi.mock("@xyflow/react", async (original) => ({
  ...(await original<typeof import("@xyflow/react")>()),
  useReactFlow: () => ({ fitView: vi.fn() }),
  ReactFlow: (props: ReactFlowProps) => (
    <div>
      {props.nodes?.map((n) =>
        n.type === "energy" ? (
          <EnergyNode
            key={n.id}
            {...(n as unknown as NodeProps<EnergyFlowNode>)}
          />
        ) : (
          <UnitNode key={n.id} {...(n as unknown as NodeProps<UnitFlowNode>)} />
        ),
      )}
      <svg>
        {props.edges?.map((e) =>
          e.type === "energy" ? (
            <EnergyEdge
              key={e.id}
              {...({
                ...e,
                sourceX: 10,
                sourceY: 80,
                targetX: 20,
                targetY: 10,
              } as EdgeProps<EnergyFlowEdge>)}
            />
          ) : (
            <path
              key={e.id}
              markerEnd={e.markerEnd ? "url(#material)" : undefined}
            />
          ),
        )}
      </svg>
    </div>
  ),
}));

vi.mock("../../canvas/layoutEngine", () => ({
  layoutGraph: async (g: { units: Array<{ name: string }> }) => ({
    positions: Object.fromEntries(
      g.units.map((u, i) => [u.name, { x: i * 160, y: 40 }]),
    ),
    routes: {},
  }),
}));

const projection: ModelProjection = {
  rev: 3,
  state_seq: 2,
  dof: 0,
  mode: "simulate",
  struct_hash: "hda-hash",
  topology: {
    units: {
      T_FEED: { type_id: "idaes.models.unit_models.feed:Feed", ports: ["outlet"] },
      M101: {
        type_id: "idaes.models.unit_models.mixer:Mixer",
        ports: ["inlet", "recycle", "outlet"],
      },
      H101: {
        type_id: "idaes.models.unit_models.heater:Heater",
        ports: ["inlet", "outlet"],
      },
      R101: {
        type_id:
          "idaes.models.unit_models.stoichiometric_reactor:StoichiometricReactor",
        ports: ["inlet", "outlet"],
      },
      F101: {
        type_id: "idaes.models.unit_models.flash:Flash",
        ports: ["inlet", "vap_outlet", "liq_outlet"],
      },
      C101: {
        type_id: "idaes.models.unit_models.pressure_changer:Compressor",
        ports: ["inlet", "outlet"],
      },
      TOL_BOT: {
        type_id: "idaes.models.unit_models.product:Product",
        ports: ["inlet"],
      },
    },
    arcs: {
      a01: { source: "fs.T_FEED.outlet", destination: "fs.M101.inlet" },
      a02: { source: "fs.M101.outlet", destination: "fs.H101.inlet" },
      a03: { source: "fs.H101.outlet", destination: "fs.R101.inlet" },
      a04: { source: "fs.R101.outlet", destination: "fs.F101.inlet" },
      a05: { source: "fs.F101.vap_outlet", destination: "fs.C101.inlet" },
      a06: { source: "fs.F101.liq_outlet", destination: "fs.TOL_BOT.inlet" },
    },
  },
  streams: [
    {
      name: "fs.a01",
      source: "fs.T_FEED.outlet",
      destination: "fs.M101.inlet",
      values: {
        temperature: 300,
        pressure: 2500000,
        flow_mol: 100,
        vapor_frac: 0,
        "mole_frac_comp[toluene]": 1,
      },
      units: { temperature: "K", pressure: "Pa", flow_mol: "mol/s" },
    },
    {
      name: "fs.a02",
      source: "fs.M101.outlet",
      destination: "fs.H101.inlet",
      values: {
        temperature: 320,
        pressure: 2500000,
        flow_mol: 150,
        vapor_frac: 0.4,
        "mole_frac_comp[toluene]": 0.6,
        "mole_frac_comp[hydrogen]": 0.4,
      },
      units: { temperature: "K", pressure: "Pa", flow_mol: "mol/s" },
    },
    {
      name: "fs.a03",
      source: "fs.H101.outlet",
      destination: "fs.R101.inlet",
      values: { temperature: 873.15, pressure: 2500000, flow_mol: 150 },
      units: { temperature: "K", pressure: "Pa", flow_mol: "mol/s" },
    },
    {
      name: "fs.a04",
      source: "fs.R101.outlet",
      destination: "fs.F101.inlet",
      values: {
        temperature: 920,
        pressure: 2500000,
        flow_mol: 150,
        "mole_frac_comp[benzene]": 0.4,
        "mole_frac_comp[methane]": 0.4,
      },
      units: { temperature: "K", pressure: "Pa", flow_mol: "mol/s" },
    },
    {
      name: "fs.a05",
      source: "fs.F101.vap_outlet",
      destination: "fs.C101.inlet",
      values: { temperature: 320, pressure: 2400000, flow_mol: 80, vapor_frac: 1 },
      units: { temperature: "K", pressure: "Pa", flow_mol: "mol/s" },
    },
    {
      name: "fs.a06",
      source: "fs.F101.liq_outlet",
      destination: "fs.TOL_BOT.inlet",
      values: { temperature: 320, pressure: 2400000, flow_mol: 70, vapor_frac: 0 },
      units: { temperature: "K", pressure: "Pa", flow_mol: "mol/s" },
    },
  ],
  variables: [
    {
      name: "fs.T_FEED.properties[0.0].temperature",
      value: 300,
      fixed: true,
      units: "K",
    },
    {
      name: "fs.T_FEED.properties[0.0].flow_mol",
      value: 100,
      fixed: true,
      units: "mol/s",
    },
    {
      name: "fs.H101.heat_duty[0.0]",
      value: 150000,
      fixed: true,
      units: "W",
    },
    {
      name: "fs.C101.work_mechanical[0.0]",
      value: 45000,
      fixed: false,
      units: "W",
    },
  ],
};

const manifest: StudioManifest = {
  rev: 3,
  struct_hash: "hda-hash",
  property_packages: [
    {
      name: "gas",
      type_id: "GenericParameterBlock",
      components: ["toluene", "benzene", "hydrogen", "methane"],
      phases: [{ name: "Vap", kind: "vapor", eos: "peng_robinson" }],
      state_definition: "FTPx",
      used_by: ["T_FEED", "M101", "H101", "R101", "F101", "C101", "TOL_BOT"],
    },
  ],
  reaction_packages: [
    {
      name: "hda_rxn",
      type_id: "ReactionParameterBlock",
      property_package: "gas",
      used_by: ["R101"],
      reactions: [
        {
          name: "R1",
          kind: "stoichiometric",
          stoichiometry: {
            "Vap:toluene": -1,
            "Vap:hydrogen": -1,
            "Vap:benzene": 1,
            "Vap:methane": 1,
          },
        },
      ],
    },
  ],
  units: [
    {
      name: "T_FEED",
      type_id: "idaes.models.unit_models.feed:Feed",
      property_package: "gas",
      ports: [{ name: "outlet", direction: "outlet" }],
      energy: [],
    },
    {
      name: "M101",
      type_id: "idaes.models.unit_models.mixer:Mixer",
      property_package: "gas",
      ports: [
        { name: "inlet", direction: "inlet" },
        { name: "recycle", direction: "inlet" },
        { name: "outlet", direction: "outlet" },
      ],
      energy: [],
    },
    {
      name: "H101",
      type_id: "idaes.models.unit_models.heater:Heater",
      property_package: "gas",
      ports: [
        { name: "inlet", direction: "inlet" },
        { name: "outlet", direction: "outlet" },
      ],
      energy: [
        {
          id: "H101.heat_duty",
          unit: "H101",
          kind: "heat",
          variable: "fs.H101.heat_duty[0.0]",
          target: "H101.heat_duty[0.0]",
        },
      ],
    },
    {
      name: "R101",
      type_id:
        "idaes.models.unit_models.stoichiometric_reactor:StoichiometricReactor",
      property_package: "gas",
      reaction_package: "hda_rxn",
      ports: [
        { name: "inlet", direction: "inlet" },
        { name: "outlet", direction: "outlet" },
      ],
      energy: [],
    },
    {
      name: "F101",
      type_id: "idaes.models.unit_models.flash:Flash",
      property_package: "gas",
      ports: [
        { name: "inlet", direction: "inlet" },
        { name: "vap_outlet", direction: "outlet" },
        { name: "liq_outlet", direction: "outlet" },
      ],
      energy: [],
    },
    {
      name: "C101",
      type_id: "idaes.models.unit_models.pressure_changer:Compressor",
      property_package: "gas",
      ports: [
        { name: "inlet", direction: "inlet" },
        { name: "outlet", direction: "outlet" },
      ],
      energy: [
        {
          id: "C101.work_mechanical",
          unit: "C101",
          kind: "work",
          variable: "fs.C101.work_mechanical[0.0]",
          target: "C101.work_mechanical[0.0]",
        },
      ],
    },
    {
      name: "TOL_BOT",
      type_id: "idaes.models.unit_models.product:Product",
      property_package: "gas",
      ports: [{ name: "inlet", direction: "inlet" }],
      energy: [],
    },
  ],
};

const preview: PatchResult = {
  ok: true,
  dry_run: true,
  dof_after: 0,
  rev: 3,
  state_seq: 2,
  struct_hash: "hda-hash",
};

const plan: BuildPlan = {
  plan_id: "plan-1",
  planner: "builtin",
  request: "Add a cooler after the Recycle Compressor",
  rev: 3,
  summary: "Cool the recycle stream",
  changes: [
    {
      kind: "add_equipment",
      description: "Insert Cooler 1 downstream of Recycle Compressor.",
    },
  ],
  assumptions: [
    {
      key: "heat_duty",
      label: "Cooler heat duty",
      units: "W",
      value: -100000,
      op_index: 0,
      note: "Initial cooler duty.",
    },
  ],
  ops: [{ op: "set_spec", target: "cooler_1.heat_duty[0]", value: -100000 }],
  preview,
};

function assertNoBannedText(context: string) {
  const text = document.body.textContent ?? "";
  expect(text, `Banned text found in ${context}`).not.toMatch(BANNED);
}

beforeEach(() => {
  setStudio({ ...initialState, projection, manifest, rev: 3 }, true);
  vi.spyOn(ws, "connectWs").mockImplementation(() => () => {});
  vi.stubGlobal(
    "URL",
    class extends URL {
      static createObjectURL = () => "blob:hydrogen";
    },
  );
  vi.spyOn(api, "examplePreview").mockResolvedValue(new Blob());
  vi.spyOn(api, "examples").mockResolvedValue({
    examples: [
      {
        id: "hda_membrane",
        preview: true,
        title: "Hydrogen Recovery",
        category: "Chemical Processes",
        ecosystem: "IDAES",
        description: "Recover hydrogen from purge gas.",
        solved: true,
      },
      {
        id: "watertap_unit",
        title: "Reverse Osmosis",
        category: "Desalination & Reverse Osmosis",
        ecosystem: "WaterTAP",
        description: "Desalinate seawater.",
        thermodynamics: ["NaCl Brine"],
      },
      {
        id: "leach_unit",
        title: "Rare Earth Leaching",
        category: "Leaching & Solvent Extraction",
        ecosystem: "PrOMMiS",
        description: "Extract rare earths from coal ash.",
      },
    ],
  });
  vi.spyOn(api, "model").mockResolvedValue(projection);
  vi.spyOn(api, "manifest").mockResolvedValue(manifest);
  vi.spyOn(api, "status").mockResolvedValue({
    rev: 3,
    state_seq: 2,
    undo_depth: 0,
    redo_depth: 0,
  });
  vi.spyOn(api, "plan").mockResolvedValue({ plan });
});

afterEach(() => {
  cleanup();
  setStudio(initialState, true);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("never exposes code jargon, internal IDs, or model paths across all views", async () => {
  render(<App />);
  await screen.findByText("Reactor Preheater");
  assertNoBannedText("initial flowsheet");

  // Walk every ribbon tab
  const ribbon = within(screen.getByRole("tablist", { name: "Simulator" }));
  for (const tab of ribbonTabs) {
    fireEvent.click(ribbon.getByRole("tab", { name: tab }));
    assertNoBannedText(`ribbon:${tab}`);
  }

  // Open every top menu
  for (const menu of menus) {
    fireEvent.click(screen.getByRole("menuitem", { name: menu }));
    assertNoBannedText(`menu:${menu}`);
    fireEvent.keyDown(document, { key: "Escape" });
  }

  // Visit every center tab and result section
  const center = within(screen.getByRole("tablist", { name: "Workspace" }));
  for (const tab of centerTabs) {
    fireEvent.click(center.getByRole("tab", { name: tab }));
    if (tab === "Examples")
      expect(
        await screen.findAllByRole("button", { name: "Open Example" }),
      ).toHaveLength(3);
    assertNoBannedText(`center:${tab}`);
    if (tab === "Results & Reports") {
      const resultsNav = within(
        screen.getByRole("navigation", { name: "Results sections" }),
      );
      for (const section of resultSections) {
        fireEvent.click(resultsNav.getByRole("button", { name: section }));
        assertNoBannedText(`results:${section}`);
      }
    }
  }
  fireEvent.click(center.getByRole("tab", { name: "Flowsheet" }));

  // Visit every Property Editor sheet across unit, stream, and energy selections
  const editorNav = within(
    screen.getByRole("navigation", { name: "Property Editor" }),
  );
  const selections: Array<[string, Partial<typeof initialState>]> = [
    [
      "unit:H101",
      { selectedUnitId: "H101", selectedArcId: null, selectedEnergyId: null },
    ],
    [
      "stream:a01",
      { selectedUnitId: null, selectedArcId: "a01", selectedEnergyId: null },
    ],
    [
      "energy:H101.heat_duty",
      {
        selectedUnitId: null,
        selectedArcId: null,
        selectedEnergyId: "H101.heat_duty",
      },
    ],
  ];
  for (const [label, sel] of selections) {
    act(() => setStudio(sel));
    for (const sheet of rightTabs) {
      fireEvent.click(editorNav.getByRole("button", { name: sheet }));
      assertNoBannedText(`editor:${label}:${sheet}`);
    }
  }

  act(() =>
    setStudio({
      multiSelection: {
        units: ["T_FEED", "M101"],
        arcs: ["a01"],
        energy: ["H101.heat_duty"],
      },
    }),
  );
  screen.getByText("4 items selected");
  assertNoBannedText("multi-selection");
  fireEvent.click(screen.getByRole("button", { name: "Clear Selection" }));

  // Open AI Assistant in Ask mode and Build with AI mode with an active plan card
  fireEvent.click(screen.getByRole("button", { name: "AI Assistant" }));
  assertNoBannedText("ai:Ask");

  const aiDrawer = within(
    document.querySelector(".ai-drawer") as HTMLElement,
  );
  fireEvent.click(aiDrawer.getByRole("button", { name: "Build with AI" }));
  fireEvent.click(
    aiDrawer.getByRole("button", {
      name: "Add a cooler after the Recycle Compressor",
    }),
  );
  fireEvent.click(aiDrawer.getByRole("button", { name: "Create Plan" }));
  await aiDrawer.findByText(plan.summary);
  assertNoBannedText("ai:Build plan card");
});
