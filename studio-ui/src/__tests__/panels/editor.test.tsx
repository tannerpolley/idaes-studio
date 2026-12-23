import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  render,
  screen,
  fireEvent,
  waitFor,
} from "@testing-library/react";
import {
  initialState,
  setStudio,
  useStudioStore,
} from "../../state/studioStore";
import editor from "../../panels/editor";
import { StreamPopover } from "../../canvas/StreamPopover";
import { api } from "../../api/http";
const energy = {
  unit: "H101",
  id: "H101.heat_duty",
  kind: "heat" as const,
  variable: "fs.H101.control_volume.heat[0.0]",
  target: "H101.control_volume.heat[0.0]",
};
const units = [
  {
    name: "T_FEED",
    type_id: "Feed",
    ports: [{ name: "outlet", direction: "outlet" as const }],
  },
  {
    name: "H101",
    type_id: "Heater",
    ports: [{ name: "inlet", direction: "inlet" as const }],
    energy: [energy],
  },
  {
    name: "C101",
    type_id: "Compressor",
    ports: [{ name: "inlet", direction: "inlet" as const }],
  },
];
const arc = { name: "a01", source: "T_FEED.outlet", destination: "H101.inlet" };
const projection = {
  rev: 3,
  dof: 0,
  state_seq: 1,
  struct_hash: "x",
  topology: {
    units: units.map(({ name, type_id }) => ({ name, type_id })),
    arcs: [arc],
  },
  variables: [
    { name: energy.variable, value: 150000, fixed: true, units: "W" },
    {
      name: "fs.T_FEED.properties[0.0].temperature",
      value: 300,
      fixed: true,
      units: "K",
    },
  ],
  streams: [
    { ...arc, values: { temperature: 300 }, units: { temperature: "K" } },
  ],
};
beforeEach(() => {
  setStudio({
    ...initialState,
    rev: 3,
    projection,
    manifest: { ...projection, units },
  });
  vi.spyOn(api, "model").mockResolvedValue(projection);
  vi.spyOn(api, "patch").mockImplementation(async (req) => ({
    ...projection,
    ok: true,
    dry_run: !!req.dry_run,
    dof_after: 1,
  }));
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
it("previews and unfixes the exact duty target", async () => {
  setStudio({ selectedEnergyId: energy.id });
  const Panel = editor["Calculation Parameters"];
  render(<Panel />);
  fireEvent.change(screen.getByLabelText("Heat Duty specification"), {
    target: { value: "Calculated" },
  });
  expect(screen.getByText("Apply").hasAttribute("disabled")).toBe(true);
  await screen.findByText("Degrees of Freedom 0 → 1");
  fireEvent.click(screen.getByText("Apply"));
  const ops = [{ op: "unfix_spec", target: energy.target }];
  expect(api.patch).toHaveBeenNthCalledWith(1, {
    expected_rev: 3,
    ops,
    dry_run: true,
  });
  expect(api.patch).toHaveBeenNthCalledWith(2, { expected_rev: 3, ops });
});
it("applies feed temperature in kelvin from the inline editor", async () => {
  setStudio({ selectedArcId: arc.name });
  render(<StreamPopover x={0} y={0} close={() => {}} />);
  fireEvent.change(screen.getByLabelText("Temperature"), {
    target: { value: "40" },
  });
  await screen.findByText("Degrees of Freedom 0 → 1");
  fireEvent.click(screen.getByText("Apply"));
  await waitFor(() =>
    expect(api.patch).toHaveBeenLastCalledWith({
      expected_rev: 3,
      ops: [
        {
          op: "set_spec",
          target: projection.variables[1].name,
          value: 313.15,
          fixed: true,
        },
      ],
    }),
  );
});
it("keeps non-feed conditions read-only", () => {
  setStudio({
    selectedArcId: arc.name,
    manifest: {
      ...projection,
      units: units.map((u) => ({ ...u, type_id: "Mixer" })),
    },
  });
  render(<StreamPopover x={0} y={0} close={() => {}} />);
  expect(screen.getByText("Not solved")).toBeTruthy();
  act(() => setStudio({ resultsRev: 3, solveStatus: "converged" }));
  expect(screen.getByText("Calculated")).toBeTruthy();
  expect(screen.queryByRole("spinbutton")).toBeNull();
});
it("reconnects a material stream atomically", () => {
  setStudio({ selectedArcId: arc.name });
  render(<editor.Connections />);
  fireEvent.change(screen.getByLabelText("Destination port"), {
    target: { value: "C101.inlet" },
  });
  fireEvent.click(screen.getByText("Reconnect"));
  expect(api.patch).toHaveBeenCalledTimes(1);
  expect(api.patch).toHaveBeenCalledWith({
    expected_rev: 3,
    ops: [
      { op: "remove_arc", name: arc.name },
      { op: "add_arc", ...arc, destination: "C101.inlet" },
    ],
  });
});
it("formats the selected heater and duty without leaking internal names", () => {
  setStudio({ selectedUnitId: "H101", unitSystem: "SI" });
  const General = editor.General,
    Thermal = editor["Thermal & Results"];
  const view = render(<General />);
  expect(view.container.textContent).toContain("Reactor Preheater");
  expect(view.container.textContent).not.toContain("H101");
  view.rerender(<Thermal />);
  expect(screen.getByText(/Heat Duty · 150000 W/)).toBeTruthy();
  fireEvent.click(screen.getByText(/Heat Duty · 150000 W/));
  const Conditions = editor["Calculation Parameters"];
  view.rerender(<Conditions />);
  expect(screen.getByDisplayValue("150000")).toBeTruthy();
});
it("connects an open inlet to a free outlet using an unused stream name", () => {
  setStudio({
    selectedUnitId: "H101",
    projection: {
      ...projection,
      topology: {
        ...projection.topology,
        arcs: Array.from({ length: 13 }, (_, i) => ({
          name: "a" + String(i + 1).padStart(2, "0"),
          source: "feed" + i + ".outlet",
          destination: "product" + i + ".inlet",
        })),
      },
    },
  });
  render(<editor.Connections />);
  fireEvent.click(screen.getByText("Connect"));
  expect(api.patch).toHaveBeenCalledWith({
    expected_rev: 3,
    ops: [
      {
        op: "add_arc",
        name: "S14",
        source: arc.source,
        destination: arc.destination,
      },
    ],
  });
});

it("formats ThermalSheet KPIs with unit conversion, hides unsolved 0 kW, shows stale notice, and jumps to Diagnostics", () => {
  setStudio({
    selectedUnitId: "H101",
    unitSystem: "Metric",
    rev: 4,
    resultsRev: null,
    solveStatus: null,
    projection: {
      ...projection,
      rev: 4,
      topology: {
        units: [
          {
            name: "H101",
            type_id: "Heater",
            kpis: { T: 310, P: 2500000, Q: 0 },
          },
        ],
        arcs: [],
      },
      variables: [
        { name: energy.variable, value: 0, fixed: false, units: "W" },
      ],
    },
    diagnostics: {
      dof: 1,
      unit_overlays: {
        H101: { uc: ["fs.H101.T"], oc: [] },
      },
    },
  });
  const Thermal = editor["Thermal & Results"];
  render(<Thermal />);
  expect(screen.getByText("36.85 °C")).toBeTruthy();
  expect(screen.getByText("25.0 bar")).toBeTruthy();
  expect(screen.queryByText(/0 kW/)).toBeNull();
  expect(screen.getByText("Heat Duty · —")).toBeTruthy();

  act(() => setStudio({ resultsRev: 3 }));
  expect(
    screen.getByText("Results out of date — edited since last solve"),
  ).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "Underconstrained · 1" }));
  expect(useStudioStore.getState()).toMatchObject({
    activeCenterTab: "Results & Reports",
    activeResultSection: "Diagnostics",
  });
});

it("links packages to thermodynamics and routes Delete Equipment through deleteItems", async () => {
  const fetchSpy = vi
    .fn()
    .mockResolvedValue(new Response("specs:\n  - target: fs.H101.heat_duty[0]\n"));
  vi.stubGlobal("fetch", fetchSpy);
  setStudio({
    selectedUnitId: "H101",
    manifest: {
      ...projection,
      units: units.map((u) =>
        u.name === "H101" ? { ...u, property_package: "hda_vle" } : u,
      ),
    },
  });
  const General = editor.General;
  render(<General />);
  fireEvent.click(screen.getByRole("button", { name: "HDA Vapor–Liquid" }));
  expect(useStudioStore.getState().activeCenterTab).toBe(
    "Compounds & Thermodynamics",
  );

  fireEvent.click(screen.getByRole("button", { name: "Delete Equipment" }));
  await waitFor(() =>
    expect(api.patch).toHaveBeenCalledWith({
      expected_rev: 3,
      ops: [
        { op: "remove_spec", target: "fs.H101.heat_duty[0]" },
        { op: "remove_arc", name: "a01" },
        { op: "remove_unit", name: "H101" },
      ],
    }),
  );
  expect(useStudioStore.getState().selectedUnitId).toBeNull();
});

it("navigates to connected streams and equipment from ConnectionsSheet", () => {
  setStudio({ selectedUnitId: "H101" });
  render(<editor.Connections />);
  fireEvent.click(screen.getByRole("button", { name: "Stream 1" }));
  expect(useStudioStore.getState()).toMatchObject({
    activeCenterTab: "Flowsheet",
    selectedArcId: "a01",
    activeRightTab: "Inlet / Outlet Streams",
    inspectorOpen: true,
  });

  act(() => setStudio({ selectedUnitId: "H101", selectedArcId: null }));
  fireEvent.click(
    screen.getByRole("button", { name: "Toluene Feed · Outlet" }),
  );
  expect(useStudioStore.getState()).toMatchObject({
    activeCenterTab: "Flowsheet",
    selectedUnitId: "T_FEED",
    activeRightTab: "Calculation Parameters",
    inspectorOpen: true,
  });
});
