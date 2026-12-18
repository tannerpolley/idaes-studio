import { api } from "../../api/http";
import {
  continuationSolve,
  initialize,
  refreshManifest,
  retryManifest,
  runDiagnostics,
  showEquation,
  showVariable,
  solveFromCurrentPoint,
} from "../../state/commands";
import { afterEach, expect, it, vi } from "vitest";
import {
  applyWsEvent,
  scheduleStatus,
  initialState,
  resultSections,
  ribbonTabs,
  setStudio,
  useStudioStore,
} from "../../state/studioStore";
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  setStudio(initialState, true);
});
it("highlights assistant edits without changing the connected client", () => {
  const next = applyWsEvent(
    { ...initialState, mcpClient: "external" },
    {
      type: "model_state_updated",
      actor: "chat:planner",
      rev: 1,
      state_seq: 1,
      seq: 1,
      dof: 0,
      timestamp: "2026-01-01T00:00:00Z",
      diff_summary: { unit_ids: ["R101"] },
    },
  );
  expect(next.recentMcpEditUnitIds).toEqual(["R101"]);
  expect(next.mcpClient).toBe("external");
  expect(next.mcpActivityFeed).toHaveLength(0);
});
it("selects only one unit, material stream or energy stream", () => {
  setStudio({ selectedUnitId: "M101" });
  setStudio({ selectedArcId: "a01" });
  expect(useStudioStore.getState()).toMatchObject({
    selectedUnitId: null,
    selectedArcId: "a01",
    selectedEnergyId: null,
  });
  setStudio(() => ({ selectedEnergyId: "heat" }));
  expect(useStudioStore.getState()).toMatchObject({
    selectedUnitId: null,
    selectedArcId: null,
    selectedEnergyId: "heat",
  });
  setStudio((s) => ({ ...s, selectedUnitId: "R101" }));
  expect(useStudioStore.getState()).toMatchObject({
    selectedUnitId: "R101",
    selectedArcId: null,
    selectedEnergyId: null,
  });
});

it("retries a busy manifest once the solver finishes", async () => {
  const manifest = { rev: 1, struct_hash: "abc" };
  const load = vi
    .spyOn(api, "manifest")
    .mockRejectedValueOnce(Error("409 Busy"))
    .mockResolvedValueOnce(manifest);
  await refreshManifest();
  expect(useStudioStore.getState().manifest).toBeNull();
  await retryManifest();
  expect(useStudioStore.getState().manifest).toEqual(manifest);
  await retryManifest();
  expect(load).toHaveBeenCalledTimes(2);
});
it("combines consecutive history updates into one status request", async () => {
  vi.useFakeTimers();
  const status = vi
    .spyOn(api, "status")
    .mockResolvedValue({ rev: 1, state_seq: 1, undo_depth: 3, redo_depth: 2 });
  scheduleStatus();
  await vi.advanceTimersByTimeAsync(100);
  scheduleStatus();
  await vi.advanceTimersByTimeAsync(149);
  expect(status).not.toHaveBeenCalled();
  await vi.advanceTimersByTimeAsync(1);
  expect(status).toHaveBeenCalledTimes(1);
  expect(useStudioStore.getState()).toMatchObject({
    undoDepth: 3,
    redoDepth: 2,
  });
});

it("orders the ribbon and results and starts without a selection or focus", () => {
  expect(ribbonTabs).toEqual([
    "Flowsheet",
    "Setup",
    "Initialization",
    "Simulation",
    "Optimization",
    "Results",
    "AI Assistant",
  ]);
  expect(resultSections).toEqual([
    "Convergence",
    "Diagnostics",
    "Equations",
    "Variables",
    "Optimization",
    "Summary Report",
  ]);
  expect(useStudioStore.getState()).toMatchObject({
    multiSelection: null,
    variableFocus: null,
    equationFocus: null,
    initMethod: "auto",
    initScope: "flowsheet",
  });
});

it.each(["selectedUnitId", "selectedArcId", "selectedEnergyId"] as const)(
  "keeps %s and multi-selection mutually exclusive",
  (key) => {
    const multiSelection = { units: ["U"], arcs: ["a"], energy: ["heat"] };
    setStudio({ [key]: "first" });
    setStudio((s) => ({ ...s, multiSelection }));
    expect(useStudioStore.getState()).toMatchObject({
      multiSelection,
      selectedUnitId: null,
      selectedArcId: null,
      selectedEnergyId: null,
    });
    setStudio((s) => ({ ...s, [key]: "second" }));
    expect(useStudioStore.getState()).toMatchObject({
      [key]: "second",
      multiSelection: null,
    });
  },
);

it("opens each inspector and clears the opposite focus", () => {
  setStudio({ equationFocus: "balance" });
  showVariable("flow");
  expect(useStudioStore.getState()).toMatchObject({
    activeCenterTab: "Results & Reports",
    activeResultSection: "Variables",
    variableFocus: "flow",
    equationFocus: null,
  });
  setStudio({ activeCenterTab: "Flowsheet" });
  showEquation("balance");
  expect(useStudioStore.getState()).toMatchObject({
    activeCenterTab: "Results & Reports",
    activeResultSection: "Equations",
    variableFocus: null,
    equationFocus: "balance",
  });
});

const queued = { job_id: "job", status: "queued" } as const;

it("initializes with optional strategy and nonempty targets", async () => {
  const start = vi.spyOn(api, "initialize").mockResolvedValue(queued);
  await initialize();
  await initialize({ targets: [] });
  await initialize({ strategy: "hook", targets: ["U"] });
  expect(start.mock.calls).toStrictEqual([
    [{ wait: false }],
    [{ wait: false }],
    [{ wait: false, strategy: "hook", targets: ["U"] }],
  ]);
  expect(useStudioStore.getState().activeJob?.job_id).toBe("job");
});

it("keeps default diagnostics and adds each extra check once", async () => {
  const run = vi.spyOn(api, "diagnostics").mockResolvedValue({
    rev: 0,
    state_seq: 0,
    report: { dof: 1 },
  });
  await runDiagnostics();
  await runDiagnostics(["svd", "structural", "jacobian_cond", "svd"]);
  expect(run.mock.calls).toEqual([
    [{ checks: ["structural", "numerical"] }],
    [{ checks: ["structural", "numerical", "svd", "jacobian_cond"] }],
  ]);
  expect(useStudioStore.getState().diagnostics).toEqual({ dof: 1 });
});

it("queues a direct solve from the current point", async () => {
  const solve = vi.spyOn(api, "solve").mockResolvedValue(queued);
  await solveFromCurrentPoint();
  expect(solve).toHaveBeenCalledWith({ wait: false, pipeline: "direct" });
  expect(useStudioStore.getState().activeJob?.job_id).toBe("job");
});

it("queues continuation with an optional initial step", async () => {
  const solve = vi.spyOn(api, "solve").mockResolvedValue(queued);
  const opts = { variable: "flow", target: 10 };
  await continuationSolve(opts);
  await continuationSolve({ ...opts, stepInit: 0.1 });
  const homotopy = { variables: ["flow"], targets: [10] };
  expect(solve.mock.calls).toStrictEqual([
    [{ wait: false, pipeline: "homotopy", homotopy }],
    [{
      wait: false,
      pipeline: "homotopy",
      homotopy: { ...homotopy, step_init: 0.1 },
    }],
  ]);
  expect(useStudioStore.getState().activeJob?.job_id).toBe("job");
});
