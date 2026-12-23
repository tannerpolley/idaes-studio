import { afterEach, describe, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import type {
  DiagnosticsReport,
  ModelProjection,
  SolveFinished,
  StudioManifest,
  WarningItem,
} from "../../api/contracts";
import { api } from "../../api/http";
import { recoveryApi, type AdvisorReport } from "../../api/recovery";
import { StreamPopover } from "../../canvas/StreamPopover";
import DiagnosticsPanel from "../../panels/DiagnosticsPanel";
import SpecFlipPanel from "../../panels/SpecFlipPanel";
import VariableInspector from "../../panels/VariableInspector";
import { AdvisorIssueList } from "../../panels/recovery/AdvisorIssueList";
import { plain } from "../../panels/recovery/labels";
import { StatusBar } from "../../shell/StatusBar";
import { StatusStrip } from "../../shell/StatusStrip";
import { Toast } from "../../shell/Toast";
import { TopCommandBar } from "../../shell/TopCommandBar";
import * as commands from "../../state/commands";
import {
  applyWsEvent,
  initialState,
  patch,
  refreshModel,
  setStudio,
  useStudioStore,
} from "../../state/studioStore";
import { message } from "../../utils/engineeringFormat";
import {
  FIXED_OUT_OF_BOUNDS_CODE,
  fixedLimitComponents,
  fixedLimitViolation,
  fixedLimitWarnings,
  hasFixedLimitViolation,
} from "../../utils/limitWarnings";

const pressureName = "fs.Feed.properties[0.0].pressure";
const enthName = "fs.Feed.properties[0.0].enth_mol";
const tempName = "fs.Feed.properties[0.0].temperature";

const pressureWarning: WarningItem = {
  code: FIXED_OUT_OF_BOUNDS_CODE,
  components: [pressureName],
  message: `${pressureName} is fixed at 200000000 Pa, above its upper limit of 100000000 Pa.`,
};

const enthWarning: WarningItem = {
  code: FIXED_OUT_OF_BOUNDS_CODE,
  components: [enthName],
  message: `${enthName} is fixed at -50000 J/mol, below its lower limit of 0 J/mol.`,
};

function makeModel(
  rev: number,
  stateSeq: number,
  diagnostics: DiagnosticsReport | null | undefined,
  variables = [
    {
      name: pressureName,
      value: 200000000,
      lb: 10000,
      ub: 100000000,
      units: "Pa",
      fixed: true,
      unit: "Feed",
    },
    {
      name: enthName,
      value: -50000,
      lb: 0,
      ub: 100000,
      units: "J/mol",
      fixed: true,
      unit: "Feed",
    },
    {
      name: tempName,
      value: 600,
      lb: 273.15,
      ub: 600,
      units: "K",
      fixed: true,
      active_bound: "ub" as const,
      unit: "Feed",
    },
  ],
): ModelProjection {
  return {
    rev,
    state_seq: stateSeq,
    dof: 0,
    mode: "simulate",
    struct_hash: "limit-hash",
    topology: {
      units: {
        Feed: { type_id: "idaes.models.unit_models.feed:Feed", ports: ["outlet"] },
        Heater: {
          type_id: "idaes.models.unit_models.heater:Heater",
          ports: ["inlet", "outlet"],
        },
      },
      arcs: {
        a01: { source: "fs.Feed.outlet", destination: "fs.Heater.inlet" },
      },
    },
    variables,
    diagnostics,
  };
}

const feedManifest: StudioManifest = {
  rev: 1,
  struct_hash: "limit-hash",
  units: [
    {
      name: "Feed",
      type_id: "idaes.models.unit_models.feed:Feed",
      ports: [{ name: "outlet", direction: "outlet" }],
    },
    {
      name: "Heater",
      type_id: "idaes.models.unit_models.heater:Heater",
      ports: [
        { name: "inlet", direction: "inlet" },
        { name: "outlet", direction: "outlet" },
      ],
    },
  ],
};

afterEach(() => {
  cleanup();
  localStorage.clear();
  setStudio(initialState, true);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("limitWarnings helper", () => {
  it("matches backend tolerance and distinguishes valid active bounds from violations", () => {
    expect(fixedLimitViolation(100, 0, 100)).toBeNull();
    expect(fixedLimitViolation(0, 0, 100)).toBeNull();
    expect(fixedLimitViolation(28.999999999999996, 29, 100)).toBeNull();
    expect(fixedLimitViolation(200, 0, 100)).toMatchObject({
      side: "above",
      kind: "upper",
      limit: 100,
    });
    expect(fixedLimitViolation(-1, 0, 100)).toMatchObject({
      side: "below",
      kind: "lower",
      limit: 0,
    });
    expect(fixedLimitViolation(null, 0, 100)).toBeNull();
    expect(fixedLimitViolation(NaN, 0, 100)).toBeNull();
    expect(
      hasFixedLimitViolation({
        name: pressureName,
        value: 200,
        lb: 0,
        ub: 100,
        fixed: false,
      }),
    ).toBe(false);
    expect(
      hasFixedLimitViolation({
        name: pressureName,
        value: 200,
        lb: 0,
        ub: 100,
        fixed: true,
      }),
    ).toBe(true);
    expect(fixedLimitWarnings(null)).toEqual([]);
    expect(
      fixedLimitWarnings({
        dof: 0,
        warnings: [
          { code: "other", message: "unrelated" },
          pressureWarning,
        ],
      }),
    ).toEqual([pressureWarning]);
    expect(
      fixedLimitComponents({
        dof: 0,
        warnings: [
          { code: "other", components: ["fs.Other.x"], message: "unrelated" },
          pressureWarning,
          enthWarning,
        ],
      }),
    ).toEqual(new Set([pressureName, enthName]));
    expect(fixedLimitComponents(null)).toEqual(new Set());
  });
});

describe("initial open, chrome, diagnostics, and notice lifecycle", () => {
  it("discloses 1 and 2 fixed_out_of_bounds warnings across Toast, TopCommandBar, StatusStrip, StatusBar, and DiagnosticsPanel", async () => {
    vi.spyOn(recoveryApi, "jobs").mockResolvedValue([]);
    const model1 = makeModel(1, 1, { dof: 0, warnings: [pressureWarning] });
    vi.spyOn(api, "model").mockResolvedValueOnce(model1);
    await refreshModel();

    render(
      <>
        <TopCommandBar />
        <StatusStrip />
        <StatusBar />
        <Toast />
        <DiagnosticsPanel />
      </>,
    );

    const dofBtn = document.querySelector(".dof")!;
    expect(dofBtn.classList.contains("oc")).toBe(true);
    expect(dofBtn.textContent).toBe("Degrees of Freedom: 0 (1 input out of range)");

    const statusStrip = document.querySelector(".status-strip")!;
    expect(statusStrip.textContent).toBe("1 specification outside limits");
    const statusButton = within(statusStrip as HTMLElement).getByRole("button");
    expect(statusButton.classList.contains("danger")).toBe(true);
    expect(statusButton.title).toContain(
      "Open Diagnostics to inspect and correct",
    );

    expect(
      document.querySelector(".status-indicator")!.classList.contains("oc"),
    ).toBe(true);

    const toast = screen.getByRole("status");
    expect(toast.textContent).toContain(
      "Feed · Pressure is fixed at 200000000 Pa, above its upper limit of 100000000 Pa.",
    );
    expect(toast.textContent).not.toContain("fs.");
    const openDiagBtn = within(toast).getByRole("button", {
      name: "Open Diagnostics",
    });

    const guidance = document.querySelector(".diag-guidance")!;
    expect(guidance.textContent).not.toContain("ready to simulate");
    expect(guidance.textContent).toContain("1 fixed specification is outside");
    expect(screen.getByText("Specification Outside Limits")).toBeTruthy();

    // Dismissing via Open Diagnostics navigates and prevents re-toast on same rev.
    fireEvent.click(openDiagBtn);
    expect(useStudioStore.getState()).toMatchObject({
      activeCenterTab: "Results & Reports",
      activeResultSection: "Diagnostics",
      notice: null,
    });
    vi.spyOn(api, "model").mockResolvedValueOnce(model1);
    await act(async () => {
      await refreshModel();
    });
    expect(useStudioStore.getState().notice).toBeNull();

    // 2 warnings at next rev surface plural labels and re-show Toast.
    const model2 = makeModel(2, 2, {
      dof: 0,
      warnings: [pressureWarning, enthWarning],
    });
    vi.spyOn(api, "model").mockResolvedValueOnce(model2);
    await act(async () => {
      await refreshModel();
    });

    expect(dofBtn.textContent).toBe(
      "Degrees of Freedom: 0 (2 inputs out of range)",
    );
    expect(statusStrip.textContent).toBe("2 specifications outside limits");
    expect(guidance.textContent).toContain("2 fixed specifications are outside");
    const toast2 = screen.getByRole("status");
    expect(toast2.textContent).toContain("Feed · Pressure");
    expect(toast2.textContent).toContain("Feed · Molar Enthalpy");

    // Dismiss button clears the toast while announcedLimitWarnings stays set, so an
    // unrelated higher-rev refresh with identical warning text does not re-toast.
    fireEvent.click(within(toast2).getByRole("button", { name: "Dismiss" }));
    expect(useStudioStore.getState().notice).toBeNull();
    expect(useStudioStore.getState().announcedLimitWarnings).toEqual(
      [
        message(pressureWarning.message),
        message(enthWarning.message),
      ].sort(),
    );

    const model3 = makeModel(3, 3, {
      dof: 0,
      warnings: [pressureWarning, enthWarning],
    });
    vi.spyOn(api, "model").mockResolvedValueOnce(model3);
    await act(async () => {
      await refreshModel();
    });
    expect(useStudioStore.getState().rev).toBe(3);
    expect(useStudioStore.getState().notice).toBeNull();
    expect(document.querySelector(".toast")).toBeNull();
  });

  it.each([
    [
      "timeout",
      "Timed out: earlier values were restored",
      "Solver timed out; previous values were restored",
    ],
    [
      "cancelled",
      "Stopped: earlier values were restored",
      "Run stopped; previous values were restored",
    ],
  ] as const)(
    "shows %s outcome in StatusStrip and preserves solver Toast across refreshModel when a limit warning is active",
    async (status, stripText, toastText) => {
      const model = makeModel(1, 1, { dof: 0, warnings: [pressureWarning] });
      vi.spyOn(api, "model").mockResolvedValueOnce(model);
      await refreshModel();

      render(
        <>
          <StatusStrip />
          <Toast />
        </>,
      );

      expect(document.querySelector(".status-strip")!.textContent).toBe(
        "1 specification outside limits",
      );

      const finished: SolveFinished = {
        type: "solve_finished",
        seq: 10,
        rev: 1,
        state_seq: 1,
        actor: "human",
        job_id: "job-1",
        status,
        kind: "solve",
        termination_condition: status,
        results_rev: null,
        timestamp: "2026-12-23T00:00:05Z",
      };
      act(() => {
        setStudio((s) => applyWsEvent(s, finished));
      });

      // Follow-up refreshModel() returns the same active limit warning.
      vi.spyOn(api, "model").mockResolvedValueOnce(model);
      await act(async () => {
        await refreshModel();
      });

      expect(document.querySelector(".status-strip")!.textContent).toBe(
        stripText,
      );
      expect(screen.getByRole("status").textContent).toBe(toastText);
      expect(useStudioStore.getState().notice).toEqual({ text: toastText });
    },
  );

  it("keeps a dismissed limit toast suppressed across reversed, subset, and empty patch warnings", async () => {
    vi.spyOn(api, "status").mockResolvedValue({
      rev: 5,
      state_seq: 5,
      undo_depth: 1,
      redo_depth: 0,
    });
    const twoWarningModel = makeModel(1, 1, {
      dof: 0,
      warnings: [pressureWarning, enthWarning],
    });
    vi.spyOn(api, "model").mockResolvedValueOnce(twoWarningModel);
    await refreshModel();

    render(<Toast />);
    fireEvent.click(
      within(screen.getByRole("status")).getByRole("button", {
        name: "Dismiss",
      }),
    );
    expect(useStudioStore.getState().notice).toBeNull();

    // (a) Reversed order [p2, p1] from patch() followed by refreshModel() with [p1, p2].
    vi.spyOn(api, "patch").mockResolvedValueOnce({
      ok: true,
      dry_run: false,
      rev: 2,
      state_seq: 2,
      struct_hash: "limit-hash",
      dof_after: 0,
      warnings: [enthWarning.message, pressureWarning.message],
    });
    vi.spyOn(api, "model").mockResolvedValueOnce(
      makeModel(2, 2, { dof: 0, warnings: [pressureWarning, enthWarning] }),
    );
    await act(async () => {
      await patch({
        op: "set_spec",
        target: tempName,
        value: 590,
        fixed: true,
      });
    });
    expect(useStudioStore.getState().notice).toBeNull();
    expect(document.querySelector(".toast")).toBeNull();

    // (b) Subset [p1] from patch() (simulating a hook-fixed second violation)
    // followed by refreshModel() with [p1, p2].
    vi.spyOn(api, "patch").mockResolvedValueOnce({
      ok: true,
      dry_run: false,
      rev: 3,
      state_seq: 3,
      struct_hash: "limit-hash",
      dof_after: 0,
      warnings: [pressureWarning.message],
    });
    vi.spyOn(api, "model").mockResolvedValueOnce(
      makeModel(3, 3, { dof: 0, warnings: [pressureWarning, enthWarning] }),
    );
    await act(async () => {
      await patch({
        op: "set_spec",
        target: tempName,
        value: 580,
        fixed: true,
      });
    });
    expect(useStudioStore.getState().notice).toBeNull();
    expect(document.querySelector(".toast")).toBeNull();

    // (c) Empty [] from patch() (simulating only a hook-fixed violation [p2])
    // followed by refreshModel() with [p2].
    vi.spyOn(api, "model").mockResolvedValueOnce(
      makeModel(4, 4, { dof: 0, warnings: [enthWarning] }),
    );
    await act(async () => {
      await refreshModel();
    });
    fireEvent.click(
      within(screen.getByRole("status")).getByRole("button", {
        name: "Dismiss",
      }),
    );
    expect(useStudioStore.getState().notice).toBeNull();

    vi.spyOn(api, "patch").mockResolvedValueOnce({
      ok: true,
      dry_run: false,
      rev: 5,
      state_seq: 5,
      struct_hash: "limit-hash",
      dof_after: 0,
      warnings: [],
    });
    vi.spyOn(api, "model").mockResolvedValueOnce(
      makeModel(5, 5, { dof: 0, warnings: [enthWarning] }),
    );
    await act(async () => {
      await patch({
        op: "set_spec",
        target: tempName,
        value: 570,
        fixed: true,
      });
    });
    expect(useStudioStore.getState().notice).toBeNull();
    expect(document.querySelector(".toast")).toBeNull();
  });

  it.each<[string, WarningItem[]]>([
    ["with active limit warnings", [pressureWarning]],
    ["without active limit warnings", []],
  ])(
    "preserves uncommitted draft precedence over a timed-out run in StatusStrip (%s)",
    (_label, warnings) => {
      const model = makeModel(1, 1, { dof: 0, warnings });
      setStudio({
        projection: model,
        diagnostics: { dof: 0, warnings },
        rev: 1,
        stateSeq: 1,
        solveStatus: "timeout",
        resultsRev: null,
        lastSolve: {
          kind: "solve",
          status: "timeout",
          rev: 1,
          termination: "timeout",
          iterations: null,
          primalInfeasibility: null,
          iterateRecovered: false,
          seconds: 5,
          message: null,
        },
        specDrafts: { [pressureName]: { value: "500" } },
      });

      render(<StatusStrip />);
      expect(document.querySelector(".status-strip")!.textContent).toBe(
        "1 uncommitted edit",
      );

      act(() => {
        setStudio({ specDrafts: {} });
      });
      expect(document.querySelector(".status-strip")!.textContent).toBe(
        "Timed out: earlier values were restored",
      );
    },
  );

  it("distinguishes unavailable diagnostics from limit violations", async () => {
    vi.spyOn(recoveryApi, "jobs").mockResolvedValue([]);
    const modelNoDiag = makeModel(1, 1, null, [
      {
        name: pressureName,
        value: 50000000,
        lb: 10000,
        ub: 100000000,
        units: "Pa",
        fixed: true,
        unit: "Feed",
      },
      {
        name: enthName,
        value: 50000,
        lb: 0,
        ub: 100000,
        units: "J/mol",
        fixed: true,
        unit: "Feed",
      },
      {
        name: tempName,
        value: 600,
        lb: 273.15,
        ub: 600,
        units: "K",
        fixed: true,
        active_bound: "ub" as const,
        unit: "Feed",
      },
    ]);
    vi.spyOn(api, "model").mockResolvedValueOnce(modelNoDiag);
    await refreshModel();

    render(
      <>
        <TopCommandBar />
        <StatusStrip />
        <StatusBar />
        <Toast />
        <DiagnosticsPanel />
      </>,
    );

    expect(document.querySelector(".dof")!.textContent).toBe(
      "Degrees of Freedom: 0 (Ready)",
    );
    expect(document.querySelector(".dof")!.classList.contains("ok")).toBe(true);
    expect(document.querySelector(".status-strip")!.textContent).toContain(
      "Not solved",
    );
    expect(
      document.querySelector(".status-indicator")!.classList.contains("oc"),
    ).toBe(false);
    expect(document.querySelector(".toast")).toBeNull();
    expect(document.querySelector(".diag-guidance")!.textContent).toBe(
      "Model is square — ready to simulate.",
    );
  });

  it("keeps remaining warning on partial fix and clears Toast and chrome on full fix", async () => {
    vi.spyOn(recoveryApi, "jobs").mockResolvedValue([]);
    vi.spyOn(api, "status").mockResolvedValue({
      rev: 3,
      state_seq: 3,
      undo_depth: 1,
      redo_depth: 0,
    });
    const startModel = makeModel(1, 1, {
      dof: 0,
      warnings: [pressureWarning, enthWarning],
    });
    vi.spyOn(api, "model").mockResolvedValueOnce(startModel);
    await refreshModel();

    render(
      <>
        <TopCommandBar />
        <StatusStrip />
        <StatusBar />
        <Toast />
      </>,
    );

    // Partial fix: pressure fixed, enth_mol still OOB.
    vi.spyOn(api, "patch").mockResolvedValueOnce({
      ok: true,
      dry_run: false,
      rev: 2,
      state_seq: 2,
      struct_hash: "limit-hash",
      dof_after: 0,
      warnings: [enthWarning.message],
    });
    vi.spyOn(api, "model").mockResolvedValueOnce(
      makeModel(2, 2, { dof: 0, warnings: [enthWarning] }),
    );
    await act(async () => {
      await patch({
        op: "set_spec",
        target: pressureName,
        value: 50000000,
        fixed: true,
      });
    });

    expect(document.querySelector(".dof")!.textContent).toBe(
      "Degrees of Freedom: 0 (1 input out of range)",
    );
    expect(document.querySelector(".status-strip")!.textContent).toBe(
      "1 specification outside limits",
    );
    expect(screen.getByRole("status").textContent).toContain(
      "Feed · Molar Enthalpy",
    );
    expect(screen.getByRole("status").textContent).not.toContain(
      "Feed · Pressure",
    );

    // Full fix: no warnings remain.
    vi.spyOn(api, "patch").mockResolvedValueOnce({
      ok: true,
      dry_run: false,
      rev: 3,
      state_seq: 3,
      struct_hash: "limit-hash",
      dof_after: 0,
      warnings: [],
    });
    vi.spyOn(api, "model").mockResolvedValueOnce(
      makeModel(3, 3, { dof: 0, warnings: [] }),
    );
    await act(async () => {
      await patch({
        op: "set_spec",
        target: enthName,
        value: 50000,
        fixed: true,
      });
    });

    expect(document.querySelector(".dof")!.textContent).toBe(
      "Degrees of Freedom: 0 (Ready)",
    );
    expect(document.querySelector(".dof")!.classList.contains("ok")).toBe(true);
    expect(document.querySelector(".status-strip")!.textContent).not.toContain(
      "outside limits",
    );
    expect(
      document.querySelector(".status-indicator")!.classList.contains("oc"),
    ).toBe(false);
    expect(document.querySelector(".toast")).toBeNull();
  });

  it("re-surfaces warning on undo, clears on redo, and preserves active limit warnings across reload and snapshot restore", async () => {
    setStudio({
      projection: makeModel(3, 3, { dof: 0, warnings: [] }),
      diagnostics: { dof: 0, warnings: [] },
      rev: 3,
      stateSeq: 3,
      undoDepth: 1,
      redoDepth: 0,
    });

    // Undo restores the OOB pressure.
    vi.spyOn(api, "status").mockResolvedValue({
      rev: 5,
      state_seq: 5,
      undo_depth: 0,
      redo_depth: 1,
    });
    vi.spyOn(api, "undo").mockResolvedValueOnce({
      ok: true,
      dry_run: false,
      rev: 4,
      state_seq: 4,
      struct_hash: "limit-hash",
      dof_after: 0,
      warnings: [pressureWarning.message],
    });
    vi.spyOn(api, "model").mockResolvedValueOnce(
      makeModel(4, 4, { dof: 0, warnings: [pressureWarning] }),
    );
    await commands.undo();
    expect(useStudioStore.getState().notice).toMatchObject({
      action: "diagnostics",
      source: "limit_warnings",
    });
    expect(useStudioStore.getState().notice?.text).toContain("Feed · Pressure");

    // Redo clears it again.
    vi.spyOn(api, "redo").mockResolvedValueOnce({
      ok: true,
      dry_run: false,
      rev: 5,
      state_seq: 5,
      struct_hash: "limit-hash",
      dof_after: 0,
      warnings: [],
    });
    vi.spyOn(api, "model").mockResolvedValueOnce(
      makeModel(5, 5, { dof: 0, warnings: [] }),
    );
    await commands.redo();
    expect(useStudioStore.getState().notice).toBeNull();

    // Reload workspace with OOB file preserves limit_warnings notice instead of "Workspace reloaded".
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("{}", { status: 200 })),
    );
    vi.spyOn(api, "model").mockResolvedValueOnce(
      makeModel(6, 6, { dof: 0, warnings: [pressureWarning] }),
    );
    vi.spyOn(api, "status").mockResolvedValueOnce({
      rev: 6,
      state_seq: 6,
      undo_depth: 0,
      redo_depth: 0,
    });
    vi.spyOn(api, "manifest").mockResolvedValueOnce(feedManifest);
    await commands.reloadWorkspace();
    expect(useStudioStore.getState().notice).toMatchObject({
      action: "diagnostics",
      source: "limit_warnings",
    });
    expect(useStudioStore.getState().notice?.text).toContain("Feed · Pressure");

    // Explicit reload re-surfaces even a previously dismissed limit warning.
    setStudio({ notice: null });
    vi.spyOn(api, "model").mockResolvedValueOnce(
      makeModel(6, 6, { dof: 0, warnings: [pressureWarning] }),
    );
    vi.spyOn(api, "status").mockResolvedValueOnce({
      rev: 6,
      state_seq: 6,
      undo_depth: 0,
      redo_depth: 0,
    });
    vi.spyOn(api, "manifest").mockResolvedValueOnce(feedManifest);
    await commands.reloadWorkspace();
    expect(useStudioStore.getState().notice).toMatchObject({
      action: "diagnostics",
      source: "limit_warnings",
    });
    expect(useStudioStore.getState().notice?.text).toContain("Feed · Pressure");

    // Snapshot restore with OOB snapshot preserves limit_warnings notice instead of "Snapshot restored".
    vi.spyOn(api, "snapshots").mockResolvedValueOnce({});
    vi.spyOn(api, "model").mockResolvedValueOnce(
      makeModel(7, 7, { dof: 0, warnings: [enthWarning] }),
    );
    vi.spyOn(api, "status").mockResolvedValueOnce({
      rev: 7,
      state_seq: 7,
      undo_depth: 0,
      redo_depth: 0,
    });
    vi.spyOn(api, "manifest").mockResolvedValueOnce(feedManifest);
    await commands.restoreSnapshot("bad_case");
    expect(useStudioStore.getState().notice).toMatchObject({
      action: "diagnostics",
      source: "limit_warnings",
    });
    expect(useStudioStore.getState().notice?.text).toContain(
      "Feed · Molar Enthalpy",
    );
  });
});

describe("SpecFlipPanel, StreamPopover, VariableInspector, and AdvisorIssueList", () => {
  it("shows saved OOB pressure and non-key enth_mol in SpecFlipPanel as editable with display-unit warnings, while ignoring valid active bounds", () => {
    const model = makeModel(1, 1, {
      dof: 0,
      warnings: [pressureWarning, enthWarning],
    });
    setStudio({
      projection: model,
      manifest: feedManifest,
      rev: 1,
      stateSeq: 1,
      unitSystem: "Metric",
      selectedUnitId: null,
    });
    render(<SpecFlipPanel />);

    // Both saved OOB pressure and non-key enth_mol appear immediately in default flowsheet view.
    expect(screen.getByText(/Feed\s+·\s+Pressure/)).toBeTruthy();
    expect(screen.getByText(/Feed\s+·\s+Molar Enthalpy/)).toBeTruthy();
    // Valid active bound temperature also appears (it is a fixed key spec) with NO warning.
    expect(screen.getByText(/Feed\s+·\s+Temperature/)).toBeTruthy();

    const rows = document.querySelectorAll(".spec-row");
    expect(rows).toHaveLength(3);

    const pressureInput = within(rows[0] as HTMLElement).getByLabelText(
      "Value",
    ) as HTMLInputElement;
    expect(pressureInput.disabled).toBe(false);
    expect(pressureInput.getAttribute("aria-invalid")).toBe("true");
    expect(within(rows[0] as HTMLElement).getByRole("status").textContent).toBe(
      "Above maximum 1000 bar",
    );

    const enthInput = within(rows[1] as HTMLElement).getByLabelText(
      "Value",
    ) as HTMLInputElement;
    expect(enthInput.disabled).toBe(false);
    expect(enthInput.getAttribute("aria-invalid")).toBe("true");
    expect(within(rows[1] as HTMLElement).getByRole("status").textContent).toBe(
      "Below minimum 0 kJ/kmol",
    );

    // Valid active bound (val === ub === 600 K) has no warning and is valid.
    const tempInput = within(rows[2] as HTMLElement).getByLabelText(
      "Value",
    ) as HTMLInputElement;
    expect(tempInput.getAttribute("aria-invalid")).toBeNull();
    expect(within(rows[2] as HTMLElement).queryByRole("status")).toBeNull();

    // Editing the OOB pressure back in range clears aria-invalid and warning.
    fireEvent.change(pressureInput, { target: { value: "500" } });
    expect(pressureInput.getAttribute("aria-invalid")).toBeNull();
    expect(within(rows[0] as HTMLElement).queryByRole("status")).toBeNull();
  });

  it("does not auto-promote or flag deactivated block variables absent from diagnostics.warnings in SpecFlipPanel", () => {
    const deactivatedEnth = "fs.Bypass.properties[0.0].enth_mol";
    const model = makeModel(
      1,
      1,
      { dof: 0, warnings: [pressureWarning] },
      [
        {
          name: pressureName,
          value: 200000000,
          lb: 10000,
          ub: 100000000,
          units: "Pa",
          fixed: true,
          unit: "Feed",
        },
        {
          name: deactivatedEnth,
          value: -50000,
          lb: 0,
          ub: 100000,
          units: "J/mol",
          fixed: true,
          unit: "Bypass",
        },
      ],
    );
    setStudio({
      projection: model,
      manifest: feedManifest,
      rev: 1,
      stateSeq: 1,
      unitSystem: "Metric",
      selectedUnitId: null,
    });
    render(<SpecFlipPanel />);

    // Only active violation is shown; deactivated non-key variable is not auto-promoted.
    expect(screen.getByText(/Feed\s+·\s+Pressure/)).toBeTruthy();
    expect(screen.queryByText(/Bypass\s+·\s+Molar Enthalpy/)).toBeNull();

    // Even when advanced variables are expanded, the deactivated variable shows
    // no saved bound warning until the user drafts an edit.
    fireEvent.click(screen.getByLabelText("Show advanced / internal variables"));
    const rows = document.querySelectorAll(".spec-row");
    expect(rows).toHaveLength(2);
    const bypassRow = rows[1] as HTMLElement;
    const bypassInput = within(bypassRow).getByLabelText(
      "Value",
    ) as HTMLInputElement;
    expect(bypassInput.getAttribute("aria-invalid")).toBeNull();
    expect(within(bypassRow).queryByRole("status")).toBeNull();

    fireEvent.change(bypassInput, { target: { value: "-10" } });
    expect(bypassInput.getAttribute("aria-invalid")).toBe("true");
    expect(within(bypassRow).getByRole("status").textContent).toBe(
      "Below minimum 0 kJ/kmol",
    );
  });

  it("renders non-default fixed OOB Feed.enth_mol in StreamPopover and suppresses duplicate SI preview warnings while keeping other warnings", async () => {
    const highEnthWarning: WarningItem = {
      code: FIXED_OUT_OF_BOUNDS_CODE,
      components: [enthName],
      message: `${enthName} is fixed at 40510.52 J/mol, above its upper limit of 40000 J/mol.`,
    };
    const deactivatedFeedVar = "fs.Feed.deactivated_block.aux_enth";
    const model = makeModel(
      1,
      1,
      { dof: 0, warnings: [pressureWarning, highEnthWarning] },
      [
        {
          name: pressureName,
          value: 200000000,
          lb: 10000,
          ub: 100000000,
          units: "Pa",
          fixed: true,
          unit: "Feed",
        },
        {
          name: enthName,
          value: 40510.52,
          lb: 0,
          ub: 40000,
          units: "J/mol",
          fixed: true,
          unit: "Feed",
        },
        {
          name: tempName,
          value: 600,
          lb: 273.15,
          ub: 600,
          units: "K",
          fixed: true,
          active_bound: "ub" as const,
          unit: "Feed",
        },
        {
          name: deactivatedFeedVar,
          value: 999999,
          lb: 0,
          ub: 100,
          units: "J/mol",
          fixed: true,
          unit: "Feed",
        },
      ],
    );
    setStudio({
      projection: model,
      manifest: feedManifest,
      rev: 1,
      stateSeq: 1,
      selectedArcId: "a01",
      unitSystem: "Metric",
    });
    vi.spyOn(api, "patch").mockResolvedValueOnce({
      ok: true,
      dry_run: true,
      rev: 1,
      state_seq: 1,
      struct_hash: "limit-hash",
      dof_before: 0,
      dof_after: 0,
      warnings: [
        "Model has 0 degrees of freedom",
        `${pressureName} is fixed at 250000000 Pa, above its upper limit of 100000000 Pa.`,
        `${enthName} is fixed at 40510.52 J/mol, above its upper limit of 40000 J/mol.`,
        "fs.Heater.heat_duty[0.0] is fixed at 2000000 W, above its upper limit of 1000000 W.",
      ],
    });

    render(<StreamPopover x={0} y={0} close={() => {}} />);

    const pressureInput = screen.getByLabelText("Pressure") as HTMLInputElement;
    expect(pressureInput.getAttribute("aria-invalid")).toBe("true");
    expect(screen.getByText("Above maximum 1000 bar")).toBeTruthy();

    // Non-default fixed OOB Feed.enth_mol is appended as an editable input with inline warning.
    const enthInput = screen.getByLabelText(
      "Molar Enthalpy",
    ) as HTMLInputElement;
    expect(enthInput.disabled).toBe(false);
    expect(enthInput.getAttribute("aria-invalid")).toBe("true");
    expect(screen.getByText("Above maximum 40000 kJ/kmol")).toBeTruthy();

    // Deactivated variable absent from diagnostics.warnings is not surfaced.
    expect(screen.queryByLabelText(/Aux Enth/i)).toBeNull();

    // Valid active bound temperature (600 K === ub) is not flagged invalid.
    const tempInput = screen.getByLabelText("Temperature") as HTMLInputElement;
    expect(tempInput.getAttribute("aria-invalid")).toBeNull();

    fireEvent.change(pressureInput, { target: { value: "2500" } });
    await screen.findByText("Degrees of Freedom 0 → 0");

    // Other-variable warning is preserved and formatted cleanly.
    expect(
      screen.getByText(
        "Heater · Heat Duty is fixed at 2000000 W, above its upper limit of 1000000 W.",
      ),
    ).toBeTruthy();
    // Duplicate SI warnings for rows already showing inline warnings and DoF warnings are suppressed.
    expect(screen.queryByText(/250000000 Pa/)).toBeNull();
    expect(screen.queryByText(/40510\.52 J\/mol/)).toBeNull();
    expect(screen.queryByText(/Model has 0 degrees of freedom/)).toBeNull();
  });

  it("formats CamelCase and lowerCamelCase fs. variable paths cleanly without leaking raw segments or termination text", () => {
    const formatted = message(
      "fs.SteamFeed.properties[0.0].pressure is fixed at 40000000 Pa, above its upper limit of 35000000 Pa.",
    );
    expect(formatted).toBe(
      "Steam Feed · Pressure is fixed at 40000000 Pa, above its upper limit of 35000000 Pa.",
    );
    expect(formatted).not.toContain(".properties[0");

    const plainLabel = plain("fs.feedUnit.properties[0.0].pressure");
    expect(plainLabel).toBe("Feed Unit · Pressure");
    expect(plainLabel).not.toContain(".properties[0");
    expect(plainLabel).not.toContain("Solver stopped");
  });

  it("distinguishes fixed OOB limits from valid active bounds in VariableInspector", async () => {
    const model = makeModel(1, 1, {
      dof: 0,
      warnings: [pressureWarning, enthWarning],
    });
    setStudio({
      projection: model,
      manifest: feedManifest,
      rev: 1,
      stateSeq: 1,
      unitSystem: "Metric",
    });
    vi.spyOn(api, "inspect").mockResolvedValue({
      total: model.variables!.length,
      projection: model,
    });

    const { container } = render(<VariableInspector />);
    await screen.findByText("Above upper limit");

    const entries = [...container.querySelectorAll("details.entry")];
    expect(entries).toHaveLength(3);

    expect(
      entries[0].querySelector(".inspection-status")!.textContent,
    ).toBe("Above upper limit");
    expect(entries[0].textContent).toContain("Specified · Above upper limit");

    expect(
      entries[1].querySelector(".inspection-status")!.textContent,
    ).toBe("Below lower limit");
    expect(entries[1].textContent).toContain("Specified · Below lower limit");

    expect(
      entries[2].querySelector(".inspection-status")!.textContent,
    ).toBe("At upper limit");
    expect(entries[2].textContent).toContain("Specified · At upper limit");
  });

  it("renders fixed_out_of_bounds critical issue alongside checks_failed in AdvisorIssueList", () => {
    const apply = vi.fn();
    const advice: AdvisorReport = {
      rev: 1,
      state_seq: 1,
      struct_hash: "limit-hash",
      generated_at: "2026-12-23T00:00:00Z",
      depth: "quick",
      stale_while_running: false,
      dof: 0,
      condition_number: null,
      summary: "1 fixed specification is outside its limits.",
      checks_run: ["structural", "fixed_out_of_bounds"],
      checks_failed: ["scaling"],
      latest_recovery_job: null,
      flowsheet_actions: [],
      issues: [
        {
          issue_id: "oob-1",
          kind: "fixed_out_of_bounds",
          severity: "critical",
          unit_id: "Feed",
          unit_type_id: "idaes.models.unit_models.feed:Feed",
          arc_id: null,
          related_unit_ids: [],
          equipment_label: "Feed",
          title: "Pressure fixed above upper limit",
          explanation:
            "Fixed at 200000000 Pa, above the upper limit of 100000000 Pa. Enter a value between 10000 Pa and 100000000 Pa in Calculation Parameters.",
          evidence: [
            {
              label: "Fixed value",
              value: 200000000,
              display: "200000000 Pa",
              threshold: "Upper limit 100000000 Pa",
            },
            {
              label: "Valid range",
              value: null,
              display: "10000 Pa to 100000000 Pa",
              threshold: null,
            },
          ],
          refs: [{ kind: "variable", name: pressureName }],
          actions: [
            {
              action_id: "act-1",
              kind: "flip_spec",
              title: "Set to upper limit",
              description:
                "Set this specification to 100000000 Pa, or edit it to another value in Calculation Parameters.",
              params: {
                kind: "flip_spec",
                unfix_target: null,
                fix_target: "Feed.properties[0.0].pressure",
                fix_value: 100000000,
                units: null,
              },
              risk: "changes_specs",
              requires_confirmation: true,
              rollback: "undo",
            },
          ],
        },
      ],
    };

    expect(plain("fixed_out_of_bounds")).toBe(
      "Fixed specification outside limits",
    );
    expect(plain(enthName)).toBe("Feed · Molar Enthalpy");

    const { container } = render(
      <AdvisorIssueList advice={advice} disabled={false} apply={apply} />,
    );

    expect(screen.getByText("Checks that failed: scaling")).toBeTruthy();
    expect(
      screen.getByText("Critical · Pressure fixed above upper limit"),
    ).toBeTruthy();
    expect(
      screen.getByText("Fixed value: 200000000 Pa (Upper limit 100000000 Pa)"),
    ).toBeTruthy();
    expect(
      screen.getByText("Valid range: 10000 Pa to 100000000 Pa"),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: "Feed · Pressure" })).toBeTruthy();
    expect(container.textContent).not.toMatch(/fs\.|properties\[0/);

    fireEvent.click(screen.getByRole("button", { name: "Set to upper limit" }));
    expect(screen.getByText("This changes a specification.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(apply).toHaveBeenCalledWith(advice.issues[0].actions[0]);
  });
});
