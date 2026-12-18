import { afterEach, beforeEach, vi, it, expect } from "vitest";
import {
  act,
  render,
  fireEvent,
  screen,
  cleanup,
  waitFor,
} from "@testing-library/react";
import type uPlot from "uplot";
import type { StudioManifest, ModelProjection } from "../../api/contracts";
import {
  listDistillationColumns,
  getDistillationProfile,
} from "../../api/distillation";
import { RightInspector } from "../../shell/RightInspector";
import { initialState, setStudio } from "../../state/studioStore";
import { describe, Summary } from "../../panels/distillation/Display";
import { StagePlot } from "../../panels/distillation/StageViews";
import { profile, estimate } from "./fixture";

const plots: {
  opts: uPlot.Options;
  data: uPlot.AlignedData;
  destroy: ReturnType<typeof vi.fn>;
}[] = [];
vi.mock("uplot", () => ({
  default: class {
    destroy = vi.fn();
    constructor(opts: uPlot.Options, data: uPlot.AlignedData) {
      plots.push({ opts, data, destroy: this.destroy });
    }
  },
}));
const fetcher = vi.fn<typeof fetch>();
const click = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const manifest = {
  units: [
    { name: "column", type_id: "distillation:TrayColumn" },
    {
      name: "native",
      type_id: "idaes.models_extra.column_models.tray_column:TrayColumn",
    },
    { name: "pump", type_id: "Pump" },
  ],
} as StudioManifest;
function mount() {
  return render(
    <RightInspector
      panels={{
        "Thermal & Results": () => <div>Standard results</div>,
        General: () => <div>General sheet</div>,
      }}
    />,
  );
}
beforeEach(() => {
  setStudio(
    {
      ...initialState,
      manifest,
      rev: 3,
      stateSeq: 7,
      selectedUnitId: "column",
      activeRightTab: "Thermal & Results",
    },
    true,
  );
  fetcher.mockReset().mockImplementation(async () => Response.json(profile));
  vi.stubGlobal("fetch", fetcher);
  plots.length = 0;
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  sessionStorage.clear();
});
it("authenticates discovery and escapes column names", async () => {
  sessionStorage.setItem("studio.token", "session");
  const signal = new AbortController().signal;
  await listDistillationColumns(signal);
  await getDistillationProfile("col/a", signal);
  expect(fetcher.mock.calls.map((c) => c[0])).toEqual([
    "/api/distillation/columns",
    "/api/distillation/col%2Fa/profile",
  ]);
  expect(fetcher.mock.calls[0][1]).toMatchObject({
    method: "GET",
    headers: { Authorization: "Bearer session" },
    signal,
  });
});
it("shows both column types only on results and leaves other slots intact", async () => {
  mount();
  await screen.findByText("Passed");
  for (const value of [
    "-1451.42 kW",
    "+918.314 kW",
    "88.6585 mol%",
    "85.3289 mol%",
    "6 (tray 5)",
    "1.770e-9",
  ])
    screen.getByText(value);
  click("General");
  screen.getByText("General sheet");
  act(() =>
    setStudio({ selectedUnitId: "pump", activeRightTab: "Thermal & Results" }),
  );
  screen.getByText("Standard results");
  expect(fetcher).toHaveBeenCalledTimes(1);
  fetcher.mockResolvedValueOnce(
    Response.json({
      ...profile,
      column: { ...profile.column, unit_id: "native" },
    }),
  );
  act(() => setStudio({ selectedUnitId: "native" }));
  await screen.findByText("Passed");
  act(() =>
    setStudio({
      multiSelection: { units: ["pump", "native"], arcs: [], energy: [] },
    }),
  );
  expect(screen.queryByText("Passed")).toBeNull();
});
it("aborts obsolete reads and ignores late responses across model and selection changes", async () => {
  const pending: ((r: Response) => void)[] = [];
  fetcher.mockImplementation(
    () => new Promise((resolve) => pending.push(resolve)),
  );
  mount();
  act(() => setStudio({ rev: 4 }));
  act(() => setStudio({ stateSeq: 8 }));
  act(() => setStudio({ selectedUnitId: "native" }));
  expect(fetcher.mock.calls.map((c) => c[1]?.signal?.aborted)).toEqual([
    true,
    true,
    true,
    false,
  ]);
  await act(async () =>
    pending[3](
      Response.json({
        ...profile,
        rev: 4,
        state_seq: 8,
        column: { ...profile.column, unit_id: "native" },
        status: "unverified",
      }),
    ),
  );
  await act(async () => {
    for (const resolve of pending.slice(0, 3)) resolve(Response.json(profile));
  });
  screen.getByText("Unverified");
  expect(screen.queryByText("Passed")).toBeNull();
});
it("renders stage and fallback tables with missing phases and expandable details", async () => {
  mount();
  await screen.findByText("Passed");
  click("Temperature");
  await screen.findByRole("table", { name: "Raw stage values" });
  screen.getByText("355.52");
  screen.getByText("377.317");
  click("Stage Table");
  screen.getByText("Pressure drop (Pa)");
  screen.getByText("feed");
  click("Component x, y and K");
  screen.getByText("K · benzene");
  screen.getByText("x · toluene");
  expect(screen.getAllByRole("row")).toHaveLength(13);
});
it("plots integer stages, phase gaps, toggleable species, traffic and log gaps, rebuilding for theme", async () => {
  const fixture = structuredClone(profile);
  fixture.stages[2].k_values.benzene = -1;
  fixture.stages[3].k_values.benzene = 0;
  fetcher.mockResolvedValueOnce(Response.json(fixture));
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(310);
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(225);
  let accent = "black";
  vi.stubGlobal("getComputedStyle", () => ({
    getPropertyValue: (name: string) => (name === "--accent" ? accent : name),
  }));
  const { unmount } = mount();
  await screen.findByText("Passed");
  async function next(name: string) {
    const count = plots.length;
    click(name);
    await waitFor(() => expect(plots).toHaveLength(count + 1));
    return plots[count];
  }
  const t = await next("Temperature");
  expect(t.opts.scales?.x.time).toBe(false);
  const ctx = {
    canvas: { width: 310 },
    fillText: vi.fn(),
    strokeStyle: "",
    save: vi.fn(),
    restore: vi.fn(),
    setLineDash: vi.fn(),
    beginPath: vi.fn(),
    moveTo: vi.fn(),
    lineTo: vi.fn(),
    stroke: vi.fn(),
  };
  const valToPos = vi.fn(() => 85);
  t.opts.hooks!.draw![0]!({
    ctx,
    valToPos,
    bbox: { left: 56, top: 8, height: 200 },
  } as unknown as uPlot);
  expect(valToPos).toHaveBeenCalledWith(6, "x", true);
  expect(ctx.setLineDash).toHaveBeenCalledWith([2, 3]);
  expect(ctx.strokeStyle).toBe("--muted");
  expect(ctx.fillText).toHaveBeenCalledWith("Feed (S6)", 85, 2);
  expect(ctx.lineTo).toHaveBeenCalledWith(85, 208);
  expect(t.data[0]).toEqual(profile.stages.map((s) => s.stage_index));
  expect(t.data[1]).toEqual(profile.stages.map((s) => s.temperature_K));
  expect(t.opts.series[1].stroke).toBe("black");
  accent = "white";
  act(() => setStudio({ theme: "dark" }));
  await waitFor(() => expect(plots).toHaveLength(2));
  expect(t.destroy).toHaveBeenCalledOnce();
  expect(plots[1].opts.series[1].stroke).toBe("white");
  const c = await next("Composition");
  expect(c.opts.series[4]).toMatchObject({ stroke: "--heat", dash: [5, 3] });
  expect(c.data[1]).toEqual(profile.stages.map((s) => s.x.benzene));
  expect(c.data[2]).toEqual(profile.stages.map((s) => s.y.benzene));
  expect(c.opts.series[1].dash).toBeUndefined();
  expect(c.opts.series[2]).toMatchObject({ dash: [5, 3], spanGaps: false });
  expect((await next("benzene")).data[1]).toEqual(
    profile.stages.map((s) => s.x.toluene),
  );
  const traffic = await next("Traffic");
  expect(traffic.data.slice(1)).toEqual([
    profile.stages.map((s) => s.liquid_flow_mol_s),
    profile.stages.map((s) => s.vapor_flow_mol_s),
  ]);
  expect((await next("K-Values")).data[1]).toEqual(
    fixture.stages.map((s) => s.k_values.benzene),
  );
  const log = await next("Log");
  expect(log.opts.scales?.y.distr).toBe(3);
  expect(log.data[1].slice(0, 4)).toEqual([
    null,
    profile.stages[1].k_values.benzene,
    null,
    null,
  ]);
  click("Raw table");
  screen.getByText("-1");
  expect(log.destroy).toHaveBeenCalledOnce();
  const last = await next("Raw table");
  unmount();
  expect(last.destroy).toHaveBeenCalledOnce();
});
it("separates calculation from solving and blocks mutation during job, stale state and preview", async () => {
  mount();
  await screen.findByText("Passed");
  click("Shortcut & Warm Start");
  const solve = screen.getByRole("button", {
    name: "Warm Start & Solve",
  }) as HTMLButtonElement;
  for (const lock of [
    { activeJob: { job_id: "job", stage: "Running" } },
    { staleWhileRunning: true },
    { paretoPreviewSnapshot: {} as ModelProjection },
  ]) {
    act(() => setStudio(lock));
    expect(solve.disabled).toBe(true);
    act(() =>
      setStudio({
        activeJob: null,
        staleWhileRunning: false,
        paretoPreviewSnapshot: null,
      }),
    );
  }
  expect(solve.disabled).toBe(false);
  fetcher.mockResolvedValueOnce(Response.json(estimate));
  click("Calculate Estimate");
  await screen.findByText("1.15721");
  screen.getByText("4.218");
  expect(fetcher).toHaveBeenCalledTimes(2);
  expect(fetcher.mock.calls[1][0]).toBe("/api/distillation/column/fug");
  expect(JSON.parse(String(fetcher.mock.calls[1][1]?.body))).toMatchObject({
    expected_rev: 3,
    expected_state_seq: 7,
    light_key: "benzene",
    heavy_key: "toluene",
    targets: {
      kind: "recovery",
      light_to_distillate: 0.9,
      heavy_to_bottoms: 0.9,
    },
    q: null,
  });
  fireEvent.change(screen.getByLabelText("Target mode"), {
    target: { value: "purity" },
  });
  fireEvent.change(screen.getByLabelText("Feed quality (q)"), {
    target: { value: "0.58" },
  });
  fetcher
    .mockResolvedValueOnce(
      Response.json({
        status: "failed",
        estimate,
        message: "Check the feed.",
        profile: null,
        initialization_job_id: "j",
        solve_job_id: null,
      }),
    )
    .mockResolvedValueOnce(Response.json({ ...profile, status: "failed" }));
  fireEvent.click(solve);
  await screen.findByText(/Check the feed/);
  expect(fetcher.mock.calls[2][0]).toBe("/api/distillation/column/warm-start");
  expect(JSON.parse(String(fetcher.mock.calls[2][1]?.body))).toMatchObject({
    targets: { kind: "purity", distillate_light: 0.9, bottoms_heavy: 0.9 },
    q: 0.58,
  });
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(4));
  expect(fetcher.mock.calls[3][0]).toBe("/api/distillation/column/profile");
  click("Summary");
  await screen.findByText("Failed");
});
it("keeps engineering labels and filters technical diagnostics", async () => {
  fetcher.mockResolvedValueOnce(
    Response.json({
      ...profile,
      warnings: ["API endpoint fs.column properties[0]"],
    }),
  );
  const { container } = mount();
  await screen.findByText("Passed");
  for (const name of [
    "Summary",
    "Composition",
    "Traffic",
    "Temperature",
    "K-Values",
    "Stage Table",
    "Shortcut & Warm Start",
  ]) {
    click(name);
    const attrs = Array.from(container.querySelectorAll("*")).flatMap((n) =>
      ["aria-label", "title", "placeholder"].map((a) => n.getAttribute(a)),
    );
    expect([container.textContent, ...attrs].join(" ")).not.toMatch(
      /\bMCP\b|\bJSON\b|\bAPI\b|\bschema\b|\bendpoint\b|\bpatch\b|\bop\b|fs\.|m\.dual|properties\[0|T_FEED|TOL_BOT|\ba0\d\b|idaes\.models|StoichiometricReactor|GenericParameterBlock|_unit\b/,
    );
  }
});
it("recovers from a busy profile and explains unsupported shortcut estimates", async () => {
  fetcher
    .mockResolvedValueOnce(new Response(null, { status: 409 }))
    .mockResolvedValueOnce(
      Response.json({
        ...profile,
        column: {
          ...profile.column,
          fug_available: false,
          fug_unavailable_reason: "A total condenser is required.",
        },
      }),
    );
  mount();
  await screen.findByText(/calculation is running/);
  click("Refresh profile");
  await screen.findByText("Passed");
  click("Shortcut & Warm Start");
  screen.getByText("A total condenser is required.");
  expect(screen.queryByText("Warm Start & Solve")).toBeNull();
});

it("humanizes Studio column diagnostics before formatting model names", () => {
  expect(describe("Check distillation:TrayColumn.")).toBe(
    "Check Studio tray distillation column.",
  );
  expect(describe("distillation:OtherColumn")).not.toContain("distillation:");
});

it("exposes a failed component balance even when overall errors pass", () => {
  const data = structuredClone(profile);
  const balances = data.summary!.balances;
  balances.passed = false;
  balances.relative_component.toluene = 0.031;
  balances.component_residual_mol_s.toluene = 0.62;
  const { rerender } = render(<Summary {...data} />);
  screen.getByText("Failed");
  screen.getByText("Max component relative error");
  screen.getByText("3.100e-2");
  balances.relative_component.toluene = null;
  rerender(<Summary {...data} />);
  screen.getByText("Unavailable");
});

it("adds new plot components and restores all when selections disappear", () => {
  const plot = (components: string[]) => (
    <StagePlot
      view="Composition"
      profile={{
        ...profile,
        column: { ...profile.column, components },
        stages: profile.stages.map((s) => ({
          ...s,
          x: { ...s.x, water: 0 },
          y: { ...s.y, water: 0 },
        })),
      }}
    />
  );
  const { rerender } = render(plot(["benzene", "toluene"]));
  click("benzene");
  rerender(plot(["benzene", "toluene", "water"]));
  screen.getByText("x · water");
  expect(screen.queryByText("x · benzene")).toBeNull();
  rerender(plot(["benzene"]));
  screen.getByText("x · benzene");
});

it("keeps edits and the profile mounted through state changes, warm failure and retry", async () => {
  mount();
  await screen.findByText("Passed");
  click("Shortcut & Warm Start");
  const q = screen.getByLabelText("Feed quality (q)") as HTMLInputElement;
  fireEvent.change(q, { target: { value: "0.61" } });
  fireEvent.change(screen.getByLabelText("Target mode"), {
    target: { value: "purity" },
  });
  const check = () => {
    expect(screen.getByLabelText("Feed quality (q)")).toBe(q);
    expect(q.value).toBe("0.61");
    screen.getByLabelText("Distillate light purity");
    expect(screen.queryByText("Loading stage profile…")).toBeNull();
  };
  const updated = { ...profile, state_seq: 8 };
  fetcher.mockResolvedValueOnce(Response.json(updated));
  act(() => setStudio({ stateSeq: 8 }));
  check();
  await waitFor(() =>
    expect(screen.queryByText("Refreshing stage profile…")).toBeNull(),
  );
  let finish!: (r: Response) => void;
  fetcher.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  click("Warm Start & Solve");
  act(() => setStudio({ stateSeq: 9 }));
  check();
  expect(fetcher).toHaveBeenCalledTimes(3);
  const latest = { ...profile, state_seq: 9 };
  fetcher.mockResolvedValueOnce(Response.json(latest));
  await act(async () =>
    finish(
      Response.json({
        status: "failed",
        message: "Check the feed.",
        profile: null,
      }),
    ),
  );
  await screen.findByText(/Check the feed/);
  check();
  fetcher
    .mockResolvedValueOnce(
      Response.json({
        status: "converged",
        profile: { ...latest, warnings: ["Returned profile"] },
      }),
    )
    .mockImplementationOnce(() => new Promise(() => {}));
  click("Warm Start & Solve");
  await screen.findByText("Returned profile");
  check();
  expect(JSON.parse(String(fetcher.mock.calls[4][1]?.body))).toMatchObject({
    expected_state_seq: 9,
    q: 0.61,
    targets: { kind: "purity" },
  });
});

it("preserves valid shortcut keys and replaces only a removed key", async () => {
  mount();
  await screen.findByText("Passed");
  click("Shortcut & Warm Start");
  const light = screen.getByLabelText("Light key") as HTMLSelectElement;
  const heavy = screen.getByLabelText("Heavy key") as HTMLSelectElement;
  fireEvent.change(light, { target: { value: "toluene" } });
  fireEvent.change(heavy, { target: { value: "benzene" } });
  fetcher.mockResolvedValueOnce(
    Response.json({
      ...profile,
      state_seq: 8,
      column: { ...profile.column, components: ["water", "toluene"] },
    }),
  );
  act(() => setStudio({ stateSeq: 8 }));
  await waitFor(() => expect(heavy.value).toBe("water"));
  expect(light.value).toBe("toluene");
});
