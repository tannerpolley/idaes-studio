import type { PropertyPackageInfo } from "../../api/contracts";
import { api } from "../../api/http";
import * as commands from "../../state/commands";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import * as navigation from "../../state/navigation";
import {
  act,
  cleanup,
  render,
  screen,
  fireEvent,
  waitFor,
  within,
} from "@testing-library/react";
import {
  initialState,
  setStudio,
  useStudioStore,
  type LastSolve,
} from "../../state/studioStore";
import { StatusBar } from "../../shell/StatusBar";
import panels from "../../panels/workspace";
import { streamCSV } from "../../panels/workspace/StreamTable";
import StreamsPanel from "../../panels/StreamsPanel";

const Compounds = panels["Compounds & Thermodynamics"],
  Streams = panels["Stream Table"],
  Report = panels["Summary Report"];
const lastSolve: LastSolve = {
  kind: "solve",
  status: "converged",
  rev: 1,
  iterations: 5,
  termination: null,
  primalInfeasibility: 5.8e-13,
  iterateRecovered: false,
  seconds: 5.3,
  message: null,
};
beforeEach(() => {
  setStudio({
    unitSystem: "Metric",
    projection: {
      rev: 1,
      state_seq: 1,
      struct_hash: "abc",
      dof: 0,
      streams: [
        {
          name: "fs.a01",
          source: "fs.T_FEED.outlet",
          destination: "fs.M101.inlet",
          values: {
            temperature: 273.15,
            pressure: 101325,
            "mole_frac_comp[toluene]": 0.8,
          },
        },
      ],
      variables: [
        { name: "fs.H101.heat_duty[0]", fixed: true, value: 2000, units: "W" },
      ],
    },
    manifest: {
      rev: 1,
      struct_hash: "abc",
      units: [
        {
          name: "H101",
          type_id: "Heater",
          energy: [
            {
              unit: "H101",
              id: "heat",
              target: "H101.heat_duty[0]",
              variable: "fs.H101.heat_duty[0]",
              kind: "heat",
            },
          ],
        },
      ],
      property_packages: [
        {
          name: "bt_vle",
          type_id: "GenericParameterBlock",
          used_by: ["T_FEED"],
          components: ["toluene"],
          phases: [{ kind: "vapor", name: "Vap", eos: "peng_robinson" }],
        },
      ],
      reaction_packages: [
        {
          name: "hda_rxn",
          type_id: "rxn",
          reactions: [
            {
              kind: "rate",
              name: "R1",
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
    },
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  setStudio(initialState, true);
  localStorage.removeItem("studio.unitSystem");
});
it("formats thermodynamics and reaction chemistry", () => {
  const { container } = render(<Compounds />);
  for (const text of [
    "Toluene",
    "Peng–Robinson",
    "Benzene–Toluene VLE",
    "HDA Reactions",
    "Toluene + Hydrogen → Benzene + Methane",
  ])
    expect(container.textContent).toContain(text);
  expect(container.textContent).not.toMatch(
    /GenericParameterBlock|T_FEED|Vap:/,
  );
});
it.each([
  ["peng_robinson", undefined, "Peng–Robinson"],
  ["other", undefined, "Other"],
  ["other", { engine: "epcsaft 0.2.2", sources: [] }, "ePC-SAFT"],
])(
  "names the model %s of the package in the status bar",
  (eos, provenance, name) => {
    const manifest = useStudioStore.getState().manifest!;
    const phases = ["liquid", "vapor"].map((kind) => ({
      kind,
      name: kind,
      eos,
    }));
    setStudio({
      manifest: {
        ...manifest,
        property_packages: [
          {
            name: "thermo",
            type_id: "generic",
            components: [],
            phases,
            provenance,
          } as PropertyPackageInfo,
        ],
      },
    });
    const { container } = render(<StatusBar />);
    expect(container.querySelector(".status-package")?.textContent).toBe(
      `Property Package: Thermo · ${name}`,
    );
  },
);
it("selects streams and exports the displayed field quantities", () => {
  render(
    <>
      <StatusBar />
      <Streams />
    </>,
  );
  fireEvent.click(screen.getByText("Stream 1"));
  expect(useStudioStore.getState().selectedArcId).toBe("a01");
  expect(screen.getByText("2 kW")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Unit System"), {
    target: { value: "Field" },
  });
  expect(localStorage.getItem("studio.unitSystem")).toBe("Field");
  for (const text of [
    "°F",
    "32",
    "psia",
    "14.696",
    "Toluene Mole Fraction",
    "Energy Streams",
  ])
    expect(screen.getByText(text)).toBeTruthy();
  const csv = streamCSV(useStudioStore.getState());
  expect(csv).toContain("Temperature (°F),Pressure (psia)");
  expect(csv).toContain("Stream 1,32,14.696");
  expect(csv).not.toMatch(/fs\.|a01|T_FEED/);
});
it("reports equipment duty and fixed specifications without internal names", () => {
  const { container } = render(<Report />);
  expect(screen.getAllByText("2 kW")).toHaveLength(2);
  expect(container.textContent).toContain("Reactor Preheater");
  expect(container.textContent).not.toMatch(/fs\.|H101|heat_duty/);
});

it("exports available mass properties alongside the molar rows", () => {
  setStudio({ unitSystem: "SI" });
  const s = useStudioStore.getState();
  Object.assign(s.projection!.streams![0].values!, {
    flow_mass: 2,
    flow_vol: 0.002,
    enth_mass: 500,
    "mass_frac_comp[NaCl]": 0.02,
    "conc_mass_comp[NaCl]": 20,
    "flow_mass_comp[NaCl]": 0.04,
  });
  const csv = streamCSV(s);
  for (const field of [
    "Mass Flow (kg/s)",
    "Volumetric Flow (m³/s)",
    "Specific Enthalpy (J/kg)",
    "NaCl Mass Fraction",
    "NaCl Concentration (kg/m³)",
    "NaCl Mass Flow (kg/s)",
    "Toluene Mole Fraction",
  ])
    expect(csv).toContain(field);
  expect(csv).not.toContain("Molar Flow");
});

function gallery(previews = false) {
  vi.spyOn(api, "examples").mockResolvedValue({
    examples: [
      {
        id: "water",
        preview: previews,
        thermodynamics: ["NaCl Brine"],
        title: "Reverse Osmosis",
        description: "Produce fresh water",
        category: "Treatment",
        ecosystem: "WaterTAP",
        solved: true,
        units: 5,
        streams: 4,
      },
      {
        id: "power",
        preview: false,
        title: "Steam Cycle",
        description: "Generate power",
        category: "Power",
        ecosystem: "IDAES",
      },
      {
        id: "flash",
        preview: previews,
        title: "Flash",
        description: "Remove water",
        category: "Chemical Processes",
        ecosystem: "IDAES",
      },
    ],
  });
  setStudio({ activeCenterTab: "Examples" });
  render(<panels.Examples />);
}
it("groups examples and scopes categories and project counts to the filters", async () => {
  gallery();
  await screen.findByText("3 examples");
  const headings = (level: number) =>
    screen.getAllByRole("heading", { level }).map((h) => h.textContent);
  expect(headings(2)).toEqual(["IDAES 2", "WaterTAP 1"]);
  expect(headings(3)).toEqual([
    "Chemical Processes 1",
    "Power 1",
    "Treatment 1",
  ]);
  const select = screen.getByLabelText("Category") as HTMLSelectElement;
  expect(
    Array.from(select.querySelectorAll("optgroup"), (g) => g.label),
  ).toEqual(["IDAES", "WaterTAP"]);
  fireEvent.change(select, { target: { value: "Power" } });
  expect(screen.getByText("1 example")).toBeTruthy();
  const water = screen.getByRole("button", { name: "WaterTAP 1" });
  fireEvent.click(water);
  expect(water.getAttribute("aria-pressed")).toBe("true");
  expect(select.value).toBe("");
  expect(Array.from(select.options, (o) => o.text)).toEqual([
    "All",
    "Treatment",
  ]);
  expect(screen.getByText("5 units · 4 streams")).toBeTruthy();
  const search = (value: string) =>
    fireEvent.change(screen.getByLabelText("Search examples"), {
      target: { value },
    });
  for (const term of ["FRESH", "brine", "watertap", "treatment"]) {
    search(term);
    expect(screen.getByText("Reverse Osmosis")).toBeTruthy();
    expect(screen.getByRole("button", { name: "IDAES 0" })).toBeTruthy();
  }
  fireEvent.change(select, { target: { value: "Treatment" } });
  search("flash");
  expect(screen.getByRole("button", { name: "IDAES 1" })).toBeTruthy();
  expect(screen.getByText("No matching examples.")).toBeTruthy();
  fireEvent.click(screen.getByText("Clear filters"));
  expect(screen.getByText("3 examples")).toBeTruthy();
  expect(
    screen.getByRole("button", { name: "All 3" }).getAttribute("aria-pressed"),
  ).toBe("true");
});
it("caches available previews and leaves missing or failed plates empty until retry", async () => {
  const errors = vi.spyOn(console, "error");
  vi.stubGlobal(
    "URL",
    class extends URL {
      static createObjectURL = vi.fn(() => "blob:water");
    },
  );
  const preview = vi
    .spyOn(api, "examplePreview")
    .mockImplementation(async (id) => {
      if (id === "flash") throw new Error("unavailable");
      return new Blob();
    });
  gallery(true);
  const plate = (title: string) =>
    screen
      .getByText(title)
      .closest("article")!
      .querySelector(".example-preview")!;
  await waitFor(() =>
    expect(plate("Reverse Osmosis").querySelector("img")?.src).toBe(
      "blob:water",
    ),
  );
  expect(plate("Steam Cycle").childElementCount).toBe(0);
  expect(plate("Flash").childElementCount).toBe(0);
  expect(preview.mock.calls).toEqual([["flash"], ["water"]]);
  fireEvent.change(screen.getByLabelText("Search examples"), {
    target: { value: "no such example" },
  });
  expect(screen.getByText("No matching examples.")).toBeTruthy();
  fireEvent.click(screen.getByText("Clear filters"));
  await waitFor(() =>
    expect(plate("Reverse Osmosis").querySelector("img")).toBeTruthy(),
  );
  expect(preview.mock.calls).toEqual([["flash"], ["water"], ["flash"]]);
  expect(errors).not.toHaveBeenCalled();
});
it.each([true, false])(
  "refreshes and fits an example with layout = %s",
  async (needs_layout) => {
    const state = useStudioStore.getState();
    vi.spyOn(api, "model").mockResolvedValue(state.projection!);
    vi.spyOn(api, "manifest").mockResolvedValue(state.manifest!);
    vi.spyOn(api, "status").mockResolvedValue({
      rev: 1,
      state_seq: 1,
      undo_depth: 0,
      redo_depth: 0,
    });
    vi.spyOn(api, "loadExample").mockResolvedValue({
      id: "water",
      rev: 1,
      state_seq: 1,
      solved: true,
      needs_layout,
    });
    const canvas = vi
      .spyOn(commands, "requestCanvas")
      .mockImplementation(() => {});
    gallery();
    fireEvent.click(
      (await screen.findByText("Reverse Osmosis"))
        .closest("article")!
        .querySelector("button")!,
    );
    expect(screen.getByText("Loading example…")).toBeTruthy();
    expect(
      screen
        .getAllByRole("article")
        .every((b) => b.querySelector("button")!.disabled),
    ).toBe(true);
    await waitFor(() =>
      expect(useStudioStore.getState().activeCenterTab).toBe("Flowsheet"),
    );
    expect(api.loadExample).toHaveBeenCalledWith("water");
    for (const fn of [api.model, api.status, api.manifest])
      expect(fn).toHaveBeenCalledOnce();
    expect(canvas.mock.calls).toEqual(
      needs_layout ? [["layout"], ["fit"]] : [["fit"]],
    );
    expect(useStudioStore.getState().solveStatus).toBe("converged");
  },
);
it("keeps the gallery usable after a failed load", async () => {
  vi.spyOn(api, "loadExample").mockRejectedValue(
    new Error("T_FEED unavailable"),
  );
  gallery();
  fireEvent.click((await screen.findAllByText("Open Example"))[0]);
  expect((await screen.findByRole("alert")).textContent).toBe(
    "Toluene Feed unavailable",
  );
  expect(screen.getAllByText("Open Example")[0].hasAttribute("disabled")).toBe(
    false,
  );
});

it("finds examples by ID, hides empty projects and shows solve figures only when known", async () => {
  vi.spyOn(api, "examples").mockResolvedValue({
    examples: [
      {
        id: "hda_membrane",
        title: "Hydrodealkylation with membrane separation",
        description: "Convert toluene to benzene",
        category: "Chemical Processes",
        ecosystem: "IDAES",
        solved: true,
        solve_time_s: 5.31,
        max_residual: 5.8e-13,
      },
      {
        id: "ro",
        title: "Reverse Osmosis",
        description: "Produce fresh water",
        category: "Treatment",
        ecosystem: "WaterTAP",
        solve_time_s: null,
        max_residual: null,
      },
    ],
  });
  render(<panels.Examples />);
  const [solved, unsolved] = await screen.findAllByRole("article");
  expect(solved.textContent).toContain("5.3 s");
  expect(solved.textContent).toContain("residual 5.8e-13");
  expect(unsolved.querySelector(".example-badge")).toBeNull();
  expect(unsolved.textContent).not.toContain("—");
  expect(
    within(screen.getByRole("group", { name: "Project" }))
      .getAllByRole("button")
      .map((b) => b.textContent),
  ).toEqual(["All 2", "IDAES 1", "WaterTAP 1"]);
  fireEvent.change(screen.getByLabelText("Search examples"), {
    target: { value: "HDA" },
  });
  expect(screen.getAllByRole("article")).toHaveLength(1);
  expect(
    screen.getByText("Hydrodealkylation with membrane separation"),
  ).toBeTruthy();
});
it("blocks opening an example while another action is pending", async () => {
  gallery();
  const [button] = await screen.findAllByRole("button", {
    name: "Open Example",
  });
  act(() => setStudio({ pendingAction: "Undoing…" }));
  expect((button as HTMLButtonElement).disabled).toBe(true);
  act(() => setStudio({ pendingAction: null }));
  expect((button as HTMLButtonElement).disabled).toBe(false);
});
it("filters stream properties and shows the selected stream on the flowsheet", () => {
  setStudio({ activeCenterTab: "Stream Table" });
  const { container } = render(<Streams />);
  const names = () =>
    Array.from(
      container.querySelectorAll(".matrix tbody th"),
      (th) => th.textContent,
    );
  expect(names()).toEqual(["Temperature", "Pressure", "Toluene Mole Fraction"]);
  const search = screen.getByLabelText("Filter properties");
  fireEvent.change(search, { target: { value: "PRESS" } });
  expect(names()).toEqual(["Pressure"]);
  fireEvent.change(search, { target: { value: "zzz" } });
  expect(screen.getByText("No matching properties.")).toBeTruthy();
  // One button per stream: the end-to-end suite counts them.
  expect(container.querySelectorAll(".matrix thead button")).toHaveLength(1);
  const show = screen.getByRole("button", { name: "Show on flowsheet" });
  expect((show as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Stream 1" }));
  expect(useStudioStore.getState().activeCenterTab).toBe("Stream Table");
  const focus = vi.spyOn(navigation, "focusStream");
  fireEvent.click(show);
  expect(focus).toHaveBeenCalledWith("a01");
  expect(useStudioStore.getState()).toMatchObject({
    activeCenterTab: "Flowsheet",
    selectedArcId: "a01",
    activeRightTab: "Inlet / Outlet Streams",
  });
});
it.each([
  ["Stream Table", Streams],
  ["Summary Report", Report],
  ["Streams", StreamsPanel],
])("says when the values in %s are not the current solution", (_, View) => {
  setStudio({ rev: 1, resultsRev: 1 });
  render(<View />);
  const stale = "Results out of date: edited since last solve";
  expect(screen.queryByText(stale)).toBeNull();
  act(() => setStudio({ rev: 2 }));
  expect(screen.getByText(stale)).toBeTruthy();
  // A previewed snapshot is its own solution.
  act(() => setStudio((s) => ({ paretoPreviewSnapshot: s.projection })));
  expect(screen.queryByText(stale)).toBeNull();
  act(() =>
    setStudio({
      paretoPreviewSnapshot: null,
      resultsRev: null,
      lastSolve: { ...lastSolve, status: "infeasible" },
    }),
  );
  expect(
    screen.getByText("Did not converge: values shown are not a solution"),
  ).toBeTruthy();
});
it("summarizes the last solve and links equipment and streams", () => {
  setStudio({ rev: 1, resultsRev: 1, lastSolve });
  const { container } = render(<Report />);
  expect(container.textContent).toContain(
    "Last solve Converged · 5 iterations · primal infeasibility 5.8e-13 · 5.3 s",
  );
  fireEvent.click(screen.getByRole("button", { name: "Reactor Preheater" }));
  expect(useStudioStore.getState()).toMatchObject({
    activeCenterTab: "Flowsheet",
    selectedUnitId: "H101",
  });
  fireEvent.click(screen.getByRole("button", { name: "Stream 1" }));
  expect(useStudioStore.getState().selectedArcId).toBe("a01");
});
it("puts each unit under its property and lists each connection once, inlets first", () => {
  const stream = useStudioStore.getState().projection!.streams![0];
  const units = { temperature: "K", pressure: "Pa" };
  setStudio((s) => ({
    selectedUnitId: "M101",
    projection: {
      ...s.projection!,
      streams: [
        {
          name: "fs.a02",
          source: "fs.M101.outlet",
          destination: "fs.H101.inlet",
          values: { temperature: 373.15, pressure: 202650 },
          units,
        },
        { ...stream, units },
        ...["M101.outlet", "M101.spare_inlet", "M101.inner.inlet"].map(
          (port) => ({
            name: "fs." + port,
            source: "fs." + port,
            destination: "fs." + port,
            values: { temperature: 273.15 },
            units,
          }),
        ),
      ],
      topology: { units: { M101: { ports: ["spare_inlet"] } } },
    },
  }));
  const { container } = render(<StreamsPanel />);
  const cells = (row: Element) =>
    Array.from(row.children, (cell) =>
      Array.from(cell.childNodes, (node) => node.textContent),
    );
  expect(cells(container.querySelector("thead tr")!)).toEqual([
    ["Property"],
    ["Stream 1", "Inlet"],
    ["Spare Inlet", "Not connected"],
    ["Stream 2", "Outlet"],
  ]);
  const rows = Array.from(container.querySelectorAll("tbody tr"), cells);
  expect(rows).toContainEqual([["Temperature", "°C"], ["0"], ["0"], ["100"]]);
  expect(rows).toContainEqual([
    ["Pressure", "bar"],
    ["1.0132"],
    ["—"],
    ["2.0265"],
  ]);
});
