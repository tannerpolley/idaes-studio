import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";
import type { ModelProjection, WsEvent } from "../../api/contracts";
import { api } from "../../api/http";
import * as ws from "../../api/ws";
import App from "../../App";
import { focusUnit as recoveryFocusUnit } from "../../panels/recovery/focus";
import * as commands from "../../state/commands";
import { loadExample } from "../../state/examples";
import {
  focusStream,
  focusUnit,
  openRef,
  runNoticeAction,
} from "../../state/navigation";
import {
  applyWsEvent,
  clearSpecDraft,
  clearSpecDrafts,
  initialState,
  isEmptyFlowsheet,
  isLocked,
  isStale,
  patch,
  refreshModel,
  refreshStatus,
  setDisplayUnit,
  setInspectorOpen,
  setSpecDraft,
  setStudio,
  showError,
  useStudioStore,
  type StudioState,
} from "../../state/studioStore";

const baseModel: ModelProjection = {
  rev: 3,
  state_seq: 3,
  dof: 0,
  struct_hash: "abc",
  topology: {
    units: { H101: { type_id: "Heater", ports: ["inlet", "outlet"] } },
    arcs: {},
  },
  variables: [
    { name: "fs.H101.heat_duty[0]", fixed: true, value: 1000, units: "W" },
    { name: "fs.H101.outlet.T[0]", fixed: false, value: 350, units: "K" },
  ],
};

afterEach(() => {
  cleanup();
  localStorage.clear();
  setStudio(initialState, true);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("selectors and store semantics", () => {
  it("keeps isStale false after a layout-only patch and true after a spec edit", async () => {
    setStudio({
      projection: baseModel,
      rev: 3,
      stateSeq: 3,
      resultsRev: 3,
      solveStatus: "converged",
    });
    expect(isStale(useStudioStore.getState())).toBe(false);

    // Layout-only patch does not bump rev.
    vi.spyOn(api, "patch").mockResolvedValueOnce({
      ok: true,
      dry_run: false,
      rev: 3,
      state_seq: 4,
      struct_hash: "abc",
    });
    vi.spyOn(api, "model").mockResolvedValueOnce({
      ...baseModel,
      rev: 3,
      state_seq: 4,
    });
    await patch({
      op: "update_canvas_layout",
      layout: { H101: { x: 10, y: 20 } },
    });
    expect(isStale(useStudioStore.getState())).toBe(false);

    // Spec edit bumps rev -> stale.
    vi.spyOn(api, "patch").mockResolvedValueOnce({
      ok: true,
      dry_run: false,
      rev: 4,
      state_seq: 5,
      struct_hash: "abc",
      dof_after: 0,
    });
    vi.spyOn(api, "model").mockResolvedValueOnce({
      ...baseModel,
      rev: 4,
      state_seq: 5,
    });
    await patch({
      op: "set_spec",
      target: "fs.H101.heat_duty[0]",
      value: 2000,
    });
    expect(isStale(useStudioStore.getState())).toBe(true);
  });

  it("returns false for isEmptyFlowsheet when topology is missing and true only when units is empty", () => {
    expect(isEmptyFlowsheet(null)).toBe(false);
    expect(
      isEmptyFlowsheet({ rev: 1, state_seq: 1, dof: 0, struct_hash: "x" }),
    ).toBe(false);
    expect(
      isEmptyFlowsheet({
        rev: 1,
        state_seq: 1,
        dof: 0,
        struct_hash: "x",
        topology: {},
      }),
    ).toBe(false);
    expect(
      isEmptyFlowsheet({
        rev: 1,
        state_seq: 1,
        dof: 0,
        struct_hash: "x",
        topology: { units: {} },
      }),
    ).toBe(true);
    expect(
      isEmptyFlowsheet({
        rev: 1,
        state_seq: 1,
        dof: 0,
        struct_hash: "x",
        topology: { units: [] },
      }),
    ).toBe(true);
    expect(isEmptyFlowsheet(baseModel)).toBe(false);
  });

  it("derives lastSolve, resultsRev, errorAction, and cancellation notice from WS solve events", () => {
    const common = {
      rev: 3,
      state_seq: 3,
      actor: "ui",
      job_id: "j1",
    };
    let s: StudioState = {
      ...initialState,
      projection: baseModel,
      rev: 3,
      stateSeq: 3,
    };
    s = applyWsEvent(s, {
      ...common,
      seq: 1,
      type: "solve_started",
      mode: "simulate",
      timestamp: "2026-01-01T00:00:00.000Z",
    });
    expect(s.solveStartedAt).toBe("2026-01-01T00:00:00.000Z");

    s = applyWsEvent(s, {
      ...common,
      seq: 2,
      type: "solve_iteration",
      timestamp: "2026-01-01T00:00:02.000Z",
      iterations: [
        { iter: 0, obj: 0, inf_pr: 1e-2, inf_du: 1e-1 },
        { iter: 5, obj: 0, inf_pr: 5.8e-13, inf_du: 1e-14 },
      ],
    });
    s = applyWsEvent(s, {
      ...common,
      seq: 3,
      type: "solve_finished",
      status: "converged",
      kind: "solve",
      termination_condition: "convergenceCriteriaSatisfied",
      // Differs from the last streamed row on purpose.
      iterations: 6,
      primal_infeasibility: 2e-14,
      timestamp: "2026-01-01T00:00:05.300Z",
    });
    expect(s.resultsRev).toBe(3);
    expect(s.lastSolve).toEqual({
      kind: "solve",
      status: "converged",
      rev: 3,
      termination: "convergenceCriteriaSatisfied",
      iterations: 6,
      primalInfeasibility: 2e-14,
      iterateRecovered: false,
      seconds: 5.3,
      message: null,
    });

    // Cancelled keeps resultsRev and sets neutral notice.
    s = applyWsEvent(s, {
      ...common,
      seq: 4,
      type: "solve_started",
      mode: "simulate",
      timestamp: "2026-01-01T00:01:00.000Z",
    });
    s = applyWsEvent(s, {
      ...common,
      seq: 5,
      type: "solve_finished",
      status: "cancelled",
      timestamp: "2026-01-01T00:01:01.000Z",
    });
    expect(s.resultsRev).toBe(3);
    expect(s.notice?.text).toContain("previous values were restored");

    // Failed clears resultsRev and sets errorAction to diagnostics.
    s = applyWsEvent(s, {
      ...common,
      seq: 6,
      type: "solve_finished",
      status: "infeasible",
      timestamp: "2026-01-01T00:02:00.000Z",
      error: { code: "SOLVE_FAILED", message: "Locally infeasible" },
    } as WsEvent);
    expect(s.resultsRev).toBeNull();
    expect(s.errorAction).toBe("diagnostics");
  });

  it("resets errorAction when error changes without specifying errorAction", () => {
    setStudio({ error: "First", errorAction: "diagnostics" });
    expect(useStudioStore.getState().errorAction).toBe("diagnostics");
    setStudio({ error: "Second" });
    expect(useStudioStore.getState().errorAction).toBeNull();
    setStudio({ error: "Third", errorAction: "files" });
    expect(useStudioStore.getState().errorAction).toBe("files");
    setStudio({ error: null });
    expect(useStudioStore.getState().errorAction).toBeNull();
  });

  it("preserves specDrafts across selection/tab/rev and displayUnits across rev, clearing on unitSystem change", async () => {
    setStudio({ projection: baseModel, rev: 3, stateSeq: 3, selectedUnitId: "H101" });
    const draft = { fixed: true, value: "2500", lb: "", ub: "" };
    setSpecDraft("fs.H101.heat_duty[0]", draft);
    setSpecDraft("fs.GONE.temp[0]", draft);
    setDisplayUnit("fs.H101.heat_duty[0]", "kW");

    // Switch selection and center tab: both survive.
    setStudio({ selectedUnitId: "Other", activeCenterTab: "Stream Table" });
    setStudio({ selectedUnitId: "H101", activeCenterTab: "Flowsheet" });
    expect(useStudioStore.getState().specDrafts["fs.H101.heat_duty[0]"]).toEqual(
      draft,
    );

    // Rev change via refreshModel prunes only vanished variables; displayUnits survive.
    vi.spyOn(api, "model").mockResolvedValue({
      ...baseModel,
      rev: 4,
      state_seq: 4,
    });
    await refreshModel();
    expect(useStudioStore.getState().specDrafts).toEqual({
      "fs.H101.heat_duty[0]": draft,
    });
    expect(useStudioStore.getState().displayUnits).toEqual({
      "fs.H101.heat_duty[0]": "kW",
    });

    // setUnitSystem clears displayUnits.
    commands.setUnitSystem("Field");
    expect(useStudioStore.getState().displayUnits).toEqual({});

    clearSpecDraft("fs.H101.heat_duty[0]");
    expect(useStudioStore.getState().specDrafts).toEqual({});
    setSpecDraft("fs.H101.heat_duty[0]", draft);
    clearSpecDrafts();
    expect(useStudioStore.getState().specDrafts).toEqual({});
  });

  it("captures projectName in refreshStatus and filters DoF warnings in patch", async () => {
    setStudio({ projection: baseModel, rev: 3, stateSeq: 3 });
    vi.spyOn(api, "status").mockResolvedValue({
      rev: 3,
      state_seq: 3,
      undo_depth: 1,
      redo_depth: 0,
      project: "HDA Plant",
    });
    await refreshStatus();
    expect(useStudioStore.getState().projectName).toBe("HDA Plant");

    vi.spyOn(api, "patch").mockResolvedValue({
      ok: true,
      dry_run: false,
      rev: 4,
      state_seq: 4,
      struct_hash: "abc",
      warnings: [
        "Model has 1 degrees of freedom in simulate mode",
        "Custom scaling note on fs.H101.heat_duty[0]",
      ],
    });
    vi.spyOn(api, "model").mockResolvedValue({
      ...baseModel,
      rev: 4,
      state_seq: 4,
    });
    await patch({ op: "set_mode", mode: "simulate" });
    expect(useStudioStore.getState().notice?.text).toContain(
      "Reactor Preheater · Heat Duty",
    );
    expect(useStudioStore.getState().notice?.text).not.toMatch(
      /degrees of freedom/i,
    );
  });

  it("keeps throwing original 409 error from patch and refreshes model in showError", async () => {
    setStudio({ projection: baseModel, rev: 3, stateSeq: 3 });
    const conflict = new Error(
      `409 {"error":{"code":"REV_CONFLICT","message":"Expected rev 3"}}`,
    );
    vi.spyOn(api, "patch").mockRejectedValue(conflict);
    const modelSpy = vi
      .spyOn(api, "model")
      .mockResolvedValue({ ...baseModel, rev: 4, state_seq: 4 });

    await expect(patch({ op: "set_mode", mode: "optimize" })).rejects.toBe(
      conflict,
    );
    showError(conflict);
    expect(useStudioStore.getState().error).toBe("Model changed; refreshed");
    expect(useStudioStore.getState().errorAction).toBe("reload");
    await waitFor(() => expect(modelSpy).toHaveBeenCalledTimes(1));
  });
});

describe("navigation and commands", () => {
  it("focusUnit lands on Flowsheet with Calculation Parameters open and openRef sets focus", () => {
    expect(recoveryFocusUnit).toBe(focusUnit);
    setStudio({
      activeCenterTab: "Results & Reports",
      activeResultSection: "Diagnostics",
      inspectorOpen: false,
      activeRightTab: "General",
    });
    const node = document.createElement("button");
    node.className = "react-flow__node";
    node.dataset.id = "H101";
    document.body.append(node);

    focusUnit("H101");
    expect(useStudioStore.getState()).toMatchObject({
      activeCenterTab: "Flowsheet",
      selectedUnitId: "H101",
      selectedArcId: null,
      inspectorOpen: true,
      activeRightTab: "Calculation Parameters",
    });
    expect(document.activeElement).toBe(node);
    node.remove();

    focusStream("a01");
    expect(useStudioStore.getState()).toMatchObject({
      activeCenterTab: "Flowsheet",
      selectedArcId: "a01",
      selectedUnitId: null,
      inspectorOpen: true,
      activeRightTab: "Inlet / Outlet Streams",
    });

    openRef({ kind: "variable", name: "fs.H101.heat_duty[0]" });
    expect(useStudioStore.getState()).toMatchObject({
      activeCenterTab: "Results & Reports",
      activeResultSection: "Variables",
      variableFocus: "fs.H101.heat_duty[0]",
      equationFocus: null,
    });

    openRef({ kind: "equation", name: "fs.H101.enthalpy_balances[0]" });
    expect(useStudioStore.getState()).toMatchObject({
      activeCenterTab: "Results & Reports",
      activeResultSection: "Equations",
      equationFocus: "fs.H101.enthalpy_balances[0]",
      variableFocus: null,
    });

    runNoticeAction("diagnostics");
    expect(useStudioStore.getState().activeResultSection).toBe("Diagnostics");
    runNoticeAction("thermodynamics");
    expect(useStudioStore.getState().activeCenterTab).toBe(
      "Compounds & Thermodynamics",
    );
    runNoticeAction("files");
    expect(useStudioStore.getState()).toMatchObject({
      leftRailOpen: true,
      leftRailTab: "Project Files",
    });
  });

  it("blocks concurrent undo clicks via pendingAction, persists theme, and gates solver drawer on viewport height", async () => {
    setStudio({ projection: baseModel, rev: 3, stateSeq: 3 });
    expect(isLocked(useStudioStore.getState())).toBe(false);

    let resolveUndo!: (v: Awaited<ReturnType<typeof api.undo>>) => void;
    const undoSpy = vi.spyOn(api, "undo").mockImplementation(
      () =>
        new Promise((r) => {
          resolveUndo = r;
        }),
    );
    vi.spyOn(api, "model").mockResolvedValue(baseModel);

    const first = commands.undo();
    expect(useStudioStore.getState().pendingAction).toBe("Undoing…");
    expect(isLocked(useStudioStore.getState())).toBe(true);

    // Repeat click while pending is ignored.
    const second = commands.undo();
    expect(undoSpy).toHaveBeenCalledTimes(1);

    resolveUndo({
      ok: true,
      dry_run: false,
      rev: 3,
      state_seq: 3,
      struct_hash: "abc",
    });
    await Promise.all([first, second]);
    expect(useStudioStore.getState().pendingAction).toBeNull();

    // Theme toggle persists.
    commands.toggleTheme();
    expect(useStudioStore.getState().theme).toBe("dark");
    expect(localStorage.getItem("studio.theme")).toBe("dark");

    // saveSnapshot, restoreSnapshot, reloadWorkspace set pendingAction and notices.
    const snapSpy = vi.spyOn(api, "snapshots").mockResolvedValue({});
    vi.spyOn(api, "status").mockResolvedValue({
      rev: 3,
      state_seq: 3,
      undo_depth: 0,
      redo_depth: 0,
    });
    vi.spyOn(api, "manifest").mockResolvedValue({ rev: 3, struct_hash: "abc" });
    await commands.saveSnapshot("base");
    expect(snapSpy).toHaveBeenCalledWith({ action: "save", name: "base" });
    expect(useStudioStore.getState().notice?.text).toBe("Saved snapshot base");
    expect(useStudioStore.getState().pendingAction).toBeNull();

    await commands.restoreSnapshot("base");
    expect(snapSpy).toHaveBeenCalledWith({ action: "restore", name: "base" });
    expect(useStudioStore.getState().notice?.text).toBe("Snapshot restored");

    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("{}", { status: 200 })),
    );
    await commands.reloadWorkspace();
    expect(useStudioStore.getState().notice?.text).toBe("Workspace reloaded");

    // Solver drawer does not auto-open below 900px height.
    vi.spyOn(api, "solve").mockResolvedValue({
      job_id: "j2",
      status: "queued",
    });
    vi.stubGlobal("innerHeight", 800);
    setStudio({ bottomDrawerOpen: false });
    await commands.solve();
    expect(useStudioStore.getState().bottomDrawerOpen).toBe(false);

    // Opens at 900px and above.
    setStudio({ activeJob: null, bottomDrawerOpen: false });
    vi.stubGlobal("innerHeight", 900);
    await commands.solve();
    expect(useStudioStore.getState().bottomDrawerOpen).toBe(true);
  });

  it("clears drafts and sets resultsRev when loadExample runs", async () => {
    setStudio({
      projection: baseModel,
      rev: 3,
      stateSeq: 3,
      specDrafts: { "fs.H101.heat_duty[0]": { fixed: true, value: "1", lb: "", ub: "" } },
    });
    vi.spyOn(api, "loadExample").mockResolvedValue({
      id: "hda",
      rev: 5,
      state_seq: 5,
      solved: true,
      needs_layout: false,
    });
    vi.spyOn(api, "model").mockResolvedValue({ ...baseModel, rev: 5, state_seq: 5 });
    vi.spyOn(api, "status").mockResolvedValue({
      rev: 5,
      state_seq: 5,
      undo_depth: 0,
      redo_depth: 0,
    });
    vi.spyOn(api, "manifest").mockResolvedValue({ rev: 5, struct_hash: "abc" });
    const canvasSpy = vi
      .spyOn(commands, "requestCanvas")
      .mockImplementation(() => {});

    await loadExample("hda");
    expect(useStudioStore.getState()).toMatchObject({
      specDrafts: {},
      resultsRev: 5,
      solveStatus: "converged",
      pendingAction: null,
    });
    expect(canvasSpy).toHaveBeenCalledWith("fit");
  });

  it("restores persisted theme and applies responsive defaults on App mount", async () => {
    localStorage.setItem("studio.theme", "dark");
    vi.stubGlobal(
      "ResizeObserver",
      class {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    );
    vi.stubGlobal("innerWidth", 1280);
    vi.spyOn(ws, "connectWs").mockImplementation(() => () => {});
    vi.spyOn(api, "model").mockResolvedValue(baseModel);
    vi.spyOn(api, "manifest").mockResolvedValue({ rev: 3, struct_hash: "abc" });
    vi.spyOn(api, "status").mockResolvedValue({
      rev: 3,
      state_seq: 3,
      undo_depth: 0,
      redo_depth: 0,
    });

    render(<App panels={{}} />);
    await waitFor(() =>
      expect(useStudioStore.getState()).toMatchObject({
        theme: "dark",
        leftRailOpen: false,
        ribbonCollapsed: true,
      }),
    );

    cleanup();
    setStudio(initialState, true);
    localStorage.setItem("studio.leftRailOpen", "true");
    localStorage.setItem("studio.ribbonCollapsed", "false");
    setInspectorOpen(false);
    render(<App panels={{}} />);
    await waitFor(() =>
      expect(useStudioStore.getState()).toMatchObject({
        leftRailOpen: true,
        ribbonCollapsed: false,
        inspectorOpen: false,
      }),
    );
  });
});
