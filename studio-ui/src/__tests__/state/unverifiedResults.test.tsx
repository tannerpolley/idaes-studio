import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import type { EdgeProps } from "@xyflow/react";
import type { ComponentType, ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ModelProjection, StudioManifest } from "../../api/contracts";
import { api, type Status } from "../../api/http";
import { FlowsheetCanvas } from "../../canvas/FlowsheetCanvas";
import { StreamEdge, type StreamFlowEdge } from "../../canvas/StreamEdge";
import { StreamPopover } from "../../canvas/StreamPopover";
import ThermalSheet from "../../panels/editor/ThermalSheet";
import SnapshotsPanel from "../../panels/SnapshotsPanel";
import StreamsPanel from "../../panels/StreamsPanel";
import StreamTable from "../../panels/workspace/StreamTable";
import SummaryReport from "../../panels/workspace/SummaryReport";
import { StatusBar } from "../../shell/StatusBar";
import { StatusStrip } from "../../shell/StatusStrip";
import * as commands from "../../state/commands";
import { loadExample } from "../../state/examples";
import {
  activeRestoredSnapshot,
  applyWsEvent,
  initialState,
  isUnverified,
  setStudio,
  useStudioStore,
  type LastSolve,
  type StudioState,
} from "../../state/studioStore";

vi.mock("@xyflow/react", async (original) => ({
  ...(await original<typeof import("@xyflow/react")>()),
  useReactFlow: () => ({
    screenToFlowPosition: (p: unknown) => p,
    fitView: () => {},
  }),
  ReactFlow: () => null,
  EdgeLabelRenderer: ({ children }: { children: ReactNode }) => (
    <foreignObject>{children}</foreignObject>
  ),
}));
vi.mock("../../canvas/layoutEngine", () => ({
  layoutGraph: async () => ({ positions: {}, routes: {} }),
}));

const outlet = {
  name: "fs.s2",
  source: "fs.Heater1.outlet",
  destination: "fs.Product1.inlet",
  values: { flow_mol: 100, temperature: 300, pressure: 1e5 },
  units: { flow_mol: "mol/s", temperature: "K", pressure: "Pa" },
};
const projection: ModelProjection = {
  rev: 4,
  state_seq: 7,
  dof: 0,
  mode: "simulate",
  struct_hash: "abc",
  topology: {
    units: {
      Feed1: { type_id: "Feed", ports: ["outlet"] },
      Heater1: { type_id: "Heater", ports: ["inlet", "outlet"] },
      Product1: { type_id: "Product", ports: ["inlet"] },
    },
    arcs: {
      s1: { source: "fs.Feed1.outlet", destination: "fs.Heater1.inlet" },
      s2: { source: "fs.Heater1.outlet", destination: "fs.Product1.inlet" },
    },
  },
  streams: [
    {
      ...outlet,
      name: "fs.s1",
      source: "fs.Feed1.outlet",
      destination: "fs.Heater1.inlet",
    },
    outlet,
  ],
  variables: [
    {
      name: "fs.Heater1.control_volume.heat[0.0]",
      value: 200000,
      fixed: true,
      units: "W",
    },
  ],
};
const manifest: StudioManifest = {
  rev: 4,
  struct_hash: "abc",
  units: [
    {
      name: "Heater1",
      type_id: "Heater",
      energy: [
        {
          id: "Heater1.heat",
          unit: "Heater1",
          kind: "heat",
          variable: "fs.Heater1.control_volume.heat[0.0]",
          target: "Heater1.control_volume.heat[0.0]",
        },
      ],
    },
  ],
};
const solved: LastSolve = {
  kind: "solve",
  status: "converged",
  rev: 4,
  termination: null,
  iterations: 5,
  primalInfeasibility: null,
  iterateRecovered: false,
  seconds: null,
  message: null,
};
const snapshot = { name: "hot_case", rev: 4, stateSeq: 7 };
const reopened: StudioState = {
  ...initialState,
  projection,
  manifest,
  rev: 4,
  stateSeq: 7,
  selectedArcId: "s2",
};
const state = useStudioStore.getState;
const Popover = () => <StreamPopover x={0} y={0} close={() => {}} />;
const Callout = () => (
  <svg>
    <StreamEdge
      {...({
        id: "s2",
        selected: true,
        sourceX: 0,
        sourceY: 0,
        targetX: 90,
        targetY: 0,
        data: { ...outlet, stream: outlet },
      } as unknown as EdgeProps<StreamFlowEdge>)}
    />
  </svg>
);
function shown(View: ComponentType) {
  const { container, unmount } = render(<View />);
  const text = container.textContent!;
  const outdated = !!container.querySelector('[data-outdated="true"]');
  unmount();
  return { text, outdated };
}

beforeEach(() => setStudio(reopened, true));
afterEach(() => {
  cleanup();
  setStudio(initialState, true);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const initial = "Not solved: calculated values are not verified by a solve";
const restored =
  "Restored snapshot “Hot Case”: calculated values are not verified by a solve";
const stale = "Results out of date: edited since last solve";
const failed = "Did not converge: values shown are not a solution";
const run = { ...solved, rev: 4 };

type Case = {
  change: Partial<StudioState>;
  unverified: boolean;
  /** Start of the status strip; "" when it stays blank. */
  strip: string;
  note: string | null;
  label: string | null;
  bar: string;
};
const cases: Record<string, Case> = {
  "reopened, never solved": {
    change: {},
    unverified: true,
    strip: "Not solved · unverified values",
    note: initial,
    label: "Not solved",
    bar: "Not solved",
  },
  "restored snapshot": {
    change: { restoredSnapshot: snapshot },
    unverified: true,
    strip: "Snapshot restored · not verified",
    note: restored,
    label: "Snapshot (unverified)",
    bar: "Not solved",
  },
  "edited after a restore": {
    change: { restoredSnapshot: snapshot, stateSeq: 8 },
    unverified: true,
    strip: "Not solved · unverified values",
    note: initial,
    label: "Not solved",
    bar: "Not solved",
  },
  converged: {
    change: { resultsRev: 4, solveStatus: "converged", lastSolve: run },
    unverified: false,
    strip: "Converged · 5 iterations",
    note: null,
    label: null,
    bar: "Converged",
  },
  "pre-solved example": {
    change: { resultsRev: 4, solveStatus: "converged" },
    unverified: false,
    strip: "",
    note: null,
    label: null,
    bar: "Converged",
  },
  "edited after a solve": {
    change: { resultsRev: 3, lastSolve: { ...run, rev: 3 } },
    unverified: false,
    strip: stale,
    note: stale,
    label: "Out of date",
    bar: "Idle",
  },
  "uncommitted edits": {
    change: { specDrafts: { a: { value: "2" } } },
    unverified: true,
    strip: "1 uncommitted edit",
    note: initial,
    label: "Not solved",
    bar: "Not solved",
  },
  running: {
    change: { activeJob: { job_id: "j", stage: "primary" } },
    unverified: true,
    strip: "Solving flowsheet",
    note: initial,
    label: "Not solved",
    bar: "Running",
  },
  failed: {
    change: { solveStatus: "failed", lastSolve: { ...run, status: "failed" } },
    unverified: true,
    strip: failed,
    note: failed,
    label: "Not solved",
    bar: "Failed",
  },
  "cancelled with verified values": {
    change: {
      resultsRev: 4,
      solveStatus: "cancelled",
      lastSolve: { ...run, status: "cancelled" },
    },
    unverified: false,
    strip: "Stopped: earlier values were restored",
    note: null,
    label: null,
    bar: "Cancelled",
  },
  "timed out before any solve": {
    change: {
      solveStatus: "timeout",
      lastSolve: { ...run, status: "timeout" },
    },
    unverified: true,
    strip: "Timed out: earlier values were restored",
    note: initial,
    label: "Not solved",
    bar: "Timeout",
  },
  "trade-off preview": {
    change: { paretoPreviewSnapshot: projection },
    unverified: false,
    strip: "",
    note: null,
    label: null,
    bar: "Idle",
  },
  "empty project": {
    change: {
      projection: { ...projection, topology: { units: {} }, streams: [] },
    },
    unverified: false,
    strip: "",
    note: null,
    label: null,
    bar: "Idle",
  },
  "nothing loaded": {
    change: { projection: null },
    unverified: false,
    strip: "",
    note: null,
    label: null,
    bar: "Idle",
  },
};

describe.each(Object.entries(cases))("%s", (name, c) => {
  beforeEach(() => setStudio(c.change));
  const hasStreams = !["empty project", "nothing loaded"].includes(name);

  it("is classified and shown in the strip and status bar", () => {
    expect(isUnverified(state())).toBe(c.unverified);
    const { text } = shown(StatusStrip);
    if (c.strip) expect(text.startsWith(c.strip)).toBe(true);
    else expect(text).toBe("");
    expect(text.endsWith("Snapshots")).toBe(
      /^(Not solved ·|Snapshot restored)/.test(c.strip),
    );
    expect(shown(StatusBar).text).toMatch(new RegExp("^Solver: " + c.bar));
  });

  it("never shows the ready colour for values no solve has verified", () => {
    render(<StatusBar />);
    const dot = document.querySelector(".status-indicator")!;
    if (c.unverified) expect(dot.classList.contains("ok")).toBe(false);
    if (name === "converged") expect(dot.classList.contains("ok")).toBe(true);
  });

  it("is noted beside every table of results", () => {
    for (const View of [StreamTable, SummaryReport, StreamsPanel]) {
      const { text, outdated } = shown(View);
      if (c.note) expect(text).toContain(c.note);
      else expect(text).not.toMatch(/not verified|out of date/i);
      if (hasStreams) expect(outdated).toBe(!!c.note);
    }
    const sheet = shown(ThermalSheet);
    expect(sheet.outdated).toBe(!!c.note);
    if (c.note) expect(sheet.text).toContain(c.note.split(":")[0]);
  });

  it.runIf(hasStreams)("is labelled when inspecting an outlet stream", () => {
    const labels = /unverified|out of date|not solved/i;
    const callout = shown(Callout).text,
      popover = shown(Popover).text;
    if (c.label) {
      expect(callout).toContain(c.label);
      expect(popover).toContain(c.label);
      expect(popover).not.toContain("Calculated");
    } else {
      expect(callout + popover).not.toMatch(labels);
      expect(popover).toContain("Calculated");
    }
  });

  it.runIf(hasStreams)("is marked on the canvas", async () => {
    const { container } = render(<FlowsheetCanvas />);
    await act(async () => {});
    const canvas = container.querySelector("main.canvas")!;
    expect(canvas.hasAttribute("data-unverified")).toBe(c.unverified);
    expect(canvas.hasAttribute("data-stale")).toBe(c.label === "Out of date");
  });

  it.runIf(hasStreams)("never calls the values initial guesses", () => {
    for (const View of [
      StatusStrip,
      StreamTable,
      SummaryReport,
      StreamsPanel,
      ThermalSheet,
      Callout,
      Popover,
    ])
      expect(shown(View).text).not.toMatch(/initial (values|guess)/i);
  });
});

describe("the next action", () => {
  const strip = () =>
    within(document.querySelector<HTMLElement>(".status-strip")!);
  const note = () =>
    within(document.querySelector<HTMLElement>(".results-note")!);

  it("runs a fully specified model and opens saved snapshots", () => {
    const solve = vi.spyOn(commands, "solve").mockResolvedValue(undefined);
    render(
      <>
        <StatusStrip />
        <StreamTable />
      </>,
    );
    fireEvent.click(strip().getByRole("button", { name: /^Not solved/ }));
    fireEvent.click(note().getByRole("button", { name: "Run Simulation" }));
    expect(solve).toHaveBeenCalledTimes(2);
    for (const place of [strip, note]) {
      act(() => setStudio({ leftRailOpen: false, leftRailTab: "Palette" }));
      const button = place().getByRole("button", { name: "Snapshots" });
      button.focus();
      expect(document.activeElement).toBe(button);
      fireEvent.click(button);
      expect(state()).toMatchObject({
        leftRailOpen: true,
        leftRailTab: "Snapshots",
      });
    }
    act(() => setStudio({ staleWhileRunning: true }));
    for (const button of [
      strip().getByRole("button", { name: /^Not solved/ }),
      note().getByRole("button", { name: "Run Simulation" }),
    ])
      expect(button).toHaveProperty("disabled", true);
  });

  it.each([
    [2, "simulate", "Not solved · needs specs", "Open Diagnostics"],
    [-1, "simulate", "Not solved · overconstrained", "Open Diagnostics"],
    [-1, "optimize", "Not solved · overconstrained", "Open Diagnostics"],
    [0, "optimize", "Not solved · unverified values", "Run Optimization"],
    // Free variables are what an optimization adjusts.
    [2, "optimize", "Not solved · unverified values", "Run Optimization"],
  ] as const)("with %i free variables to %s", (dof, mode, text, action) => {
    const solve = vi.spyOn(commands, "solve").mockResolvedValue(undefined);
    setStudio({ projection: { ...projection, dof, mode } });
    render(
      <>
        <StatusStrip />
        <SummaryReport />
      </>,
    );
    for (const button of [
      strip().getByRole("button", { name: text }),
      note().getByRole("button", { name: action }),
    ]) {
      setStudio({ activeResultSection: "Summary Report" });
      solve.mockClear();
      fireEvent.click(button);
      const runs = action !== "Open Diagnostics";
      expect(solve).toHaveBeenCalledTimes(runs ? 1 : 0);
      expect(state().activeResultSection).toBe(
        runs ? "Summary Report" : "Diagnostics",
      );
    }
  });

  it("moves focus into the snapshots and says they are open", async () => {
    const Drawer = () =>
      useStudioStore((s) => s.leftRailOpen && s.leftRailTab === "Snapshots") ? (
        <SnapshotsPanel />
      ) : null;
    vi.spyOn(api, "snapshots").mockResolvedValue({ snapshots: [] });
    render(
      <>
        <Drawer />
        <StatusStrip />
        <StreamTable />
      </>,
    );
    for (const place of [strip, note]) {
      act(() => setStudio({ leftRailOpen: true, leftRailTab: "Palette" }));
      const button = place().getByRole("button", { name: "Snapshots" });
      expect(button.getAttribute("aria-expanded")).toBe("false");
      // The second click finds the drawer already open.
      for (let i = 0; i < 2; i++) {
        button.focus();
        fireEvent.click(button);
        expect(button.getAttribute("aria-expanded")).toBe("true");
        await waitFor(() =>
          expect(document.activeElement).toBe(
            screen.getByLabelText("Snapshot name"),
          ),
        );
      }
    }
  });

  it("announces a state once, without the buttons beside it", () => {
    render(
      <>
        <StatusStrip />
        <StreamTable />
        <SummaryReport />
        <StreamsPanel />
        <ThermalSheet />
      </>,
    );
    const live = () =>
      [...document.querySelectorAll('[aria-live], [role="status"]')].map(
        (el) => [el.getAttribute("aria-live"), el.textContent],
      );
    expect(live()).toEqual([["polite", "Not solved · unverified values"]]);
    act(() => setStudio(cases["edited after a solve"].change));
    expect(live()).toEqual([["polite", stale]]);
    act(() => setStudio(cases.running.change));
    expect(live()).toEqual([["off", "Solving flowsheet"]]);
  });

  it.each([
    [0, "simulate", "Run Simulation"],
    [2, "optimize", "Run Optimization"],
    [2, "simulate", "Open Diagnostics"],
  ] as const)(
    "after an edit past a failure with %i free variables to %s",
    (dof, mode, action) => {
      const solve = vi.spyOn(commands, "solve").mockResolvedValue(undefined);
      setStudio({
        ...cases.failed.change,
        rev: 5,
        projection: { ...projection, rev: 5, dof, mode },
      });
      render(<StreamTable />);
      const buttons = note().getAllByRole("button");
      expect(buttons.map((b) => b.textContent)).toEqual([action]);
      fireEvent.click(buttons[0]);
      expect(solve).toHaveBeenCalledTimes(dof && mode === "simulate" ? 0 : 1);
    },
  );

  it("sends a failed run to Diagnostics", () => {
    setStudio(cases.failed.change);
    render(<StreamTable />);
    expect(
      note()
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual(["Open Diagnostics"]);
  });
});

it("copies that a reopened model is not solved", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  render(<SummaryReport />);
  screen.getByText("Solver: Not solved (unverified)");
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Copy Report" }));
  });
  const text = writeText.mock.calls[0][0] as string;
  expect(text).toContain(initial);
  expect(text).toContain("Not solved (unverified)");
});

it("copies the status note without its buttons", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  setStudio({ restoredSnapshot: snapshot });
  render(<SummaryReport />);
  screen.getByRole("button", { name: "Run Simulation" });
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Copy Report" }));
  });
  const text = writeText.mock.calls[0][0] as string;
  expect(text).toContain(restored);
  expect(text).toContain("Not solved (snapshot restored)");
  expect(text).toContain("200 kW");
  expect(text).not.toMatch(/Run Simulation|Snapshots|Open Diagnostics/);
  // The copy that was measured is gone and the screen still has its buttons.
  expect(screen.getAllByText("Summary Report")).toHaveLength(1);
  screen.getByRole("button", { name: "Run Simulation" });
});

describe("restoring a snapshot", () => {
  const status: Status = {
    rev: 4,
    state_seq: 8,
    seq: 30,
    undo_depth: 0,
    redo_depth: 0,
    active_job: null,
    last_finished: null,
  };
  const event = {
    type: "solve_finished",
    seq: 40,
    rev: 4,
    state_seq: 8,
    actor: "human",
    job_id: "a",
    timestamp: "2026-01-01T00:00:00Z",
    status: "converged",
  } as const;
  beforeEach(async () => {
    vi.spyOn(api, "snapshots").mockResolvedValue({ snapshots: [] });
    vi.spyOn(api, "status").mockResolvedValue(status);
    vi.spyOn(api, "manifest").mockResolvedValue(manifest);
    vi.spyOn(api, "model").mockResolvedValue({ ...projection, state_seq: 8 });
    // The page last saw a converged run.
    setStudio({
      outcomeSeq: 20,
      resultsRev: 4,
      solveStatus: "converged",
      lastSolve: run,
    });
    await commands.restoreSnapshot("hot_case");
  });

  it("never counts as a solve", () => {
    expect(state()).toMatchObject({
      restoredSnapshot: { name: "hot_case", rev: 4, stateSeq: 8 },
      resultsRev: null,
      solveStatus: null,
      lastSolve: null,
    });
    expect(activeRestoredSnapshot(state())?.name).toBe("hot_case");
    expect(shown(StatusStrip).text).toContain("Snapshot restored");
  });

  it("is forgotten after a solve, an example or a reload", async () => {
    const { restoredSnapshot } = state();
    setStudio((s) => applyWsEvent(s, event));
    expect(state()).toMatchObject({ restoredSnapshot: null, resultsRev: 4 });

    setStudio({ restoredSnapshot });
    vi.spyOn(api, "loadExample").mockResolvedValue({
      solved: false,
      rev: 4,
    } as Awaited<ReturnType<typeof api.loadExample>>);
    await loadExample("hda");
    expect(state().restoredSnapshot).toBeNull();

    setStudio({ restoredSnapshot });
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("{}")),
    );
    await commands.reloadWorkspace();
    expect(state().restoredSnapshot).toBeNull();
  });
});
