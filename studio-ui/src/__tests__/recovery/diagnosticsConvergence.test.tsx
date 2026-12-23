import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { ModelProjection } from "../../api/contracts";
import {
  recoveryApi,
  type AdvisorReport,
  type RecoveryReport,
} from "../../api/recovery";
import ActivityFeed, { recordActivity } from "../../panels/ActivityFeed";
import DiagnosticsPanel from "../../panels/DiagnosticsPanel";
import { StageLadder } from "../../panels/recovery/StageLadder";
import SolverChart from "../../panels/SolverChart";
import diagnosticsCss from "../../panels/diagnostics.css?raw";
import {
  initialState,
  setStudio,
  useStudioStore,
} from "../../state/studioStore";
import advisor from "./fixtures/advisor_report.json";
import failed from "./fixtures/recovery_report_failed.json";

const projection: ModelProjection = {
  rev: 7,
  state_seq: 18,
  dof: 1,
  struct_hash: "diag-hash",
  topology: {
    units: {
      T_FEED: { type_id: "idaes.models.unit_models.feed:Feed" },
      H101: { type_id: "idaes.models.unit_models.heater:Heater" },
    },
    arcs: {
      a01: { source: "fs.T_FEED.outlet", destination: "fs.H101.inlet" },
    },
  },
  variables: [
    {
      name: "fs.H101.outlet.temperature[0]",
      value: 450,
      fixed: false,
      units: "K",
    },
  ],
  equations: [
    {
      name: "fs.H101.control_volume.enthalpy_balances[0]",
      active: true,
    },
  ],
};

beforeEach(() => {
  setStudio(
    {
      ...initialState,
      projection,
      rev: 7,
      stateSeq: 18,
      activeCenterTab: "Results & Reports",
      activeResultSection: "Diagnostics",
      inspectorOpen: false,
      activeRightTab: "General",
    },
    true,
  );
  vi.spyOn(recoveryApi, "jobs").mockResolvedValue([]);
  vi.spyOn(recoveryApi, "advise").mockResolvedValue(advisor as AdvisorReport);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  setStudio(initialState, true);
});

it("orders DoF guidance, advisor issues, DM blocks, and warnings above the collapsed 7-step recovery ladder", async () => {
  setStudio({
    diagnostics: {
      dof: 1,
      dm: {
        underconstrained: [
          {
            variables: ["fs.H101.outlet.temperature[0]"],
            equations: ["fs.H101.control_volume.enthalpy_balances[0]"],
          },
        ],
      },
      warnings: [
        {
          code: "bad_scaling",
          message: "Poor scaling detected",
          components: ["fs.H101.outlet.temperature[0]"],
        },
      ],
    },
  });

  const { container } = render(<DiagnosticsPanel />);
  fireEvent.click(screen.getByRole("button", { name: "Check Convergence" }));
  await screen.findByText(advisor.summary);

  const dofHeading = screen.getByText("Degrees of Freedom 1");
  const guidance = screen.getByText(
    "1 specification missing — fix one free feed or equipment specification.",
  );
  const advisorSummary = screen.getByText(advisor.summary);
  const dmHeading = screen.getByText(/Underspecified Equipment · 1/);
  const warningsHeading = screen.getByText("Model Warnings");
  const recoveryHeading = screen.getByText("Convergence Recovery");

  const inOrder = [
    dofHeading,
    guidance,
    advisorSummary,
    dmHeading,
    warningsHeading,
    recoveryHeading,
  ];
  for (let i = 0; i < inOrder.length - 1; i++) {
    expect(
      inOrder[i].compareDocumentPosition(inOrder[i + 1]) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  }

  const disclosure = container.querySelector(
    "details.rc-ladder-disclosure",
  ) as HTMLDetailsElement;
  expect(disclosure).toBeTruthy();
  expect(disclosure.open).toBe(false);
  expect(disclosure.querySelectorAll("ol.rc-ladder > li")).toHaveLength(7);

  fireEvent.click(disclosure.querySelector("summary")!);
  expect(disclosure.open).toBe(true);
  fireEvent.click(disclosure.querySelector("summary")!);
  expect(disclosure.open).toBe(false);
});

it("shows over-specified guidance and auto-expands the recovery ladder when a report exists", async () => {
  vi.mocked(recoveryApi.jobs).mockResolvedValue([
    { ...failed, status: "failed", failed_stage: "solve", ...failed.evidence },
  ]);
  vi.spyOn(recoveryApi, "report").mockResolvedValue(failed as RecoveryReport);
  setStudio({
    diagnostics: { dof: -2 },
  });

  const { container } = render(<DiagnosticsPanel />);
  screen.getByText("Over-specified by 2 — unfix 2 specifications.");
  await screen.findByText(failed.message);

  const disclosure = container.querySelector(
    "details.rc-ladder-disclosure",
  ) as HTMLDetailsElement;
  expect(disclosure.open).toBe(true);
  expect(disclosure.querySelectorAll("ol.rc-ladder > li")).toHaveLength(7);
});

it("navigates from Diagnostics unit chips, stream chips, DM members, and warning refs without raw paths", () => {
  setStudio({
    diagnostics: {
      dof: 1,
      dm: {
        underconstrained: [
          {
            variables: ["fs.H101.outlet.temperature[0]"],
            equations: ["fs.H101.control_volume.enthalpy_balances[0]"],
          },
        ],
      },
      unit_overlays: {
        H101: { uc: ["fs.H101.outlet.temperature[0]"] },
      },
      arc_overlays: {
        a01: { uc: ["fs.a01"] },
      },
      warnings: [
        {
          code: "large_residual",
          message: "Imbalance on heater",
          components: ["fs.H101.control_volume.enthalpy_balances[0]"],
        },
      ],
    },
  });

  const { container } = render(<DiagnosticsPanel />);
  expect(container.textContent).not.toMatch(/fs\.|properties\[0|T_FEED|\ba01\b/);

  fireEvent.click(screen.getByRole("button", { name: "Reactor Preheater" }));
  expect(useStudioStore.getState()).toMatchObject({
    activeCenterTab: "Flowsheet",
    selectedUnitId: "H101",
    selectedArcId: null,
    inspectorOpen: true,
    activeRightTab: "Calculation Parameters",
  });

  fireEvent.click(screen.getByRole("button", { name: "Stream 1" }));
  expect(useStudioStore.getState()).toMatchObject({
    activeCenterTab: "Flowsheet",
    selectedArcId: "a01",
    selectedUnitId: null,
    inspectorOpen: true,
    activeRightTab: "Inlet / Outlet Streams",
  });

  fireEvent.click(
    screen.getByRole("button", { name: "Reactor Preheater · Outlet Temperature" }),
  );
  expect(useStudioStore.getState()).toMatchObject({
    activeCenterTab: "Results & Reports",
    activeResultSection: "Variables",
    variableFocus: "fs.H101.outlet.temperature[0]",
    equationFocus: null,
  });

  const eqButtons = screen.getAllByRole("button", {
    name: "Reactor Preheater · Energy Balance",
  });
  expect(eqButtons.length).toBeGreaterThanOrEqual(2);
  fireEvent.click(eqButtons[0]);
  expect(useStudioStore.getState()).toMatchObject({
    activeCenterTab: "Results & Reports",
    activeResultSection: "Equations",
    equationFocus: "fs.H101.control_volume.enthalpy_balances[0]",
    variableFocus: null,
  });
});

it("navigates from Advisor refs and RecoveryReport worst_equation and failed unit init results", async () => {
  const customAdvisor: AdvisorReport = {
    ...(advisor as AdvisorReport),
    issues: [
      ...(advisor as AdvisorReport).issues,
      {
        issue_id: "3",
        kind: "badly_scaled_variable",
        severity: "info",
        unit_id: null,
        unit_type_id: null,
        arc_id: "a01",
        related_unit_ids: [],
        equipment_label: "a01",
        title: "Stream flow poorly scaled",
        explanation: "Check feed stream scaling.",
        evidence: [],
        refs: [],
        actions: [],
      },
    ],
  };
  vi.mocked(recoveryApi.advise).mockResolvedValue(customAdvisor);

  render(<DiagnosticsPanel />);
  fireEvent.click(screen.getByRole("button", { name: "Check Convergence" }));
  await screen.findByText(advisor.summary);

  fireEvent.click(
    screen.getByRole("button", {
      name: "Reactor Preheater · Outlet Temperature",
    }),
  );
  expect(useStudioStore.getState()).toMatchObject({
    activeCenterTab: "Results & Reports",
    activeResultSection: "Variables",
    variableFocus: "fs.H101.outlet.temperature[0]",
  });

  fireEvent.click(
    screen.getByRole("button", { name: "Reactor Preheater · Energy Balance" }),
  );
  expect(useStudioStore.getState()).toMatchObject({
    activeCenterTab: "Results & Reports",
    activeResultSection: "Equations",
    equationFocus: "fs.H101.control_volume.enthalpy_balances[0]",
  });

  fireEvent.click(screen.getByRole("button", { name: "Stream 1" }));
  expect(useStudioStore.getState()).toMatchObject({
    activeCenterTab: "Flowsheet",
    selectedArcId: "a01",
    inspectorOpen: true,
    activeRightTab: "Inlet / Outlet Streams",
  });

  cleanup();
  const report = structuredClone(failed) as RecoveryReport;
  report.stages.find((s) => s.id === "unit_initialize")!.units = [
    {
      unit_id: "F102",
      method: "default_initializer",
      status: "failed",
      message: "Initialization did not converge",
    },
  ];
  const { container } = render(<StageLadder report={report} />);
  expect(container.textContent).not.toContain("fs.");

  fireEvent.click(
    screen.getByRole("button", { name: "Reactor Preheater · Energy Balance" }),
  );
  expect(useStudioStore.getState()).toMatchObject({
    activeResultSection: "Equations",
    equationFocus: "fs.H101.control_volume.enthalpy_balances[0]",
  });

  fireEvent.click(screen.getByRole("button", { name: "Benzene Flash" }));
  expect(useStudioStore.getState()).toMatchObject({
    activeCenterTab: "Flowsheet",
    selectedUnitId: "F102",
    inspectorOpen: true,
    activeRightTab: "Calculation Parameters",
  });
});

it("shows failure outcome and Diagnostics action in SolverChart when a solve fails with no iterations", () => {
  setStudio({
    iterations: [],
    solveStatus: "failed",
    lastSolve: {
      kind: "solve",
      status: "failed",
      rev: 7,
      iterations: null,
      termination: null,
      primalInfeasibility: null,
      iterateRecovered: false,
      seconds: 0.3,
      message: "1 specification is missing",
    },
    activeCenterTab: "Flowsheet",
    activeResultSection: "Convergence",
  });

  render(<SolverChart />);
  expect(
    screen.queryByText("Run the simulation to view convergence."),
  ).toBeNull();
  expect(screen.getByText(/Did not converge · 0\.3 s/)).toBeTruthy();
  expect(screen.getByText("1 specification is missing")).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "Open Diagnostics" }));
  expect(useStudioStore.getState()).toMatchObject({
    activeCenterTab: "Results & Reports",
    activeResultSection: "Diagnostics",
  });
});

it("shows compact summary strip, stale notice, and readable stage labels in SolverChart", () => {
  setStudio({
    rev: 9,
    resultsRev: 7,
    iterations: [{ iter: 5, obj: 1.2, inf_pr: 1e-10, inf_du: 2e-9 }],
    solveStatus: "converged",
    lastSolve: {
      kind: "solve",
      status: "converged",
      rev: 7,
      iterations: 5,
      termination: null,
      primalInfeasibility: 1e-10,
      iterateRecovered: false,
      seconds: 2.4,
      message: null,
    },
  });

  const { rerender } = render(<SolverChart />);
  expect(
    screen.getByText("Converged · 5 iterations · primal infeasibility 1.0e-10 · 2.4 s"),
  ).toBeTruthy();
  expect(
    screen.getByText("Results out of date — edited since last solve"),
  ).toBeTruthy();

  setStudio({
    activeJob: { job_id: "j1", stage: "tear_warm_start" },
    iterations: [],
  });
  rerender(<SolverChart />);
  expect(screen.getByText("Warm-starting recycle loops")).toBeTruthy();
});

it("formats ActivityFeed entries with tabular timestamps, readable stage labels, and no banned words", () => {
  const base = {
    rev: 7,
    state_seq: 18,
    actor: "mcp:assistant",
    timestamp: "2026-01-15T12:34:56Z",
  };
  recordActivity({
    ...base,
    seq: 9001,
    type: "activity_logged",
    message: "Applied flowsheet patch",
  });
  recordActivity({
    ...base,
    seq: 9002,
    type: "solve_stage_changed",
    job_id: "j1",
    stage: "unit_initialize",
  });
  recordActivity({
    ...base,
    seq: 9003,
    type: "solve_finished",
    job_id: "j1",
    status: "failed",
    error: {
      code: "SOLVE_FAILED",
      message: "Model has 1 degrees of freedom",
    },
  });

  const { container } = render(<ActivityFeed />);
  expect(screen.getByText("Flowsheet updated")).toBeTruthy();
  expect(screen.getByText("Initializing equipment")).toBeTruthy();
  expect(
    screen.getByText("Simulation did not converge — 1 specification is missing"),
  ).toBeTruthy();
  expect(container.querySelectorAll("time.activity-time").length).toBeGreaterThanOrEqual(3);
  expect(container.textContent).not.toMatch(
    /\bMCP\b|\bJSON\b|\bAPI\b|\bpatch\b|fs\.|properties\[0/,
  );
});

it("keeps diagnostics.css strictly monochrome without color literals, box-shadow, or .unit selectors", () => {
  expect(diagnosticsCss).not.toMatch(
    /#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?)\s*\(|box-shadow/i,
  );
  expect(diagnosticsCss).not.toMatch(
    /(?:^|[^a-zA-Z0-9_-])\.unit(?![a-zA-Z0-9_-])/,
  );
  for (const [, name] of diagnosticsCss.matchAll(/var\(--([\w-]+)/g)) {
    expect([
      "bg",
      "surface",
      "raised",
      "text",
      "muted",
      "border",
      "mono",
    ]).toContain(name);
  }
});

it("keeps zero-count DM partitions neutral, collapses >3 square blocks, and focuses owning unit for unsupported subblocks", () => {
  setStudio({
    diagnostics: {
      dof: 1,
      dm: {
        underconstrained: [
          {
            variables: ["fs.H101.outlet.temperature[0]"],
            equations: ["fs.H101.control_volume.enthalpy_balances[0]"],
          },
        ],
        overconstrained: [],
        square: Array.from({ length: 5 }, (_, i) => ({
          variables: [`fs.H101.v${i}`],
          equations: [`fs.H101.e${i}`],
        })),
        well_constrained: Array.from({ length: 5 }, (_, i) => ({
          variables: [`fs.H101.wv${i}`],
          equations: [`fs.H101.we${i}`],
        })),
      },
      unsupported: [
        {
          name: "fs.H101.egb",
          type_id: "ExternalGreyBoxBlock",
          reason: "Custom external model",
        },
      ],
    },
  });

  const { container } = render(<DiagnosticsPanel />);

  const ocEntry = screen
    .getByText("Overspecified Equipment · 0")
    .closest(".entry");
  expect(ocEntry).toBeTruthy();
  expect(ocEntry?.classList.contains("oc")).toBe(false);

  const ucEntry = screen
    .getByText("Underspecified Equipment · 1")
    .closest(".entry");
  expect(ucEntry?.classList.contains("uc")).toBe(true);

  const squareDetails = screen
    .getByText("Square · 5")
    .closest("details") as HTMLDetailsElement | null;
  expect(squareDetails).toBeTruthy();
  expect(squareDetails?.open).toBe(false);

  const wellDetails = screen
    .getByText("Well constrained · 5")
    .closest("details") as HTMLDetailsElement | null;
  expect(wellDetails).toBeTruthy();
  expect(wellDetails?.open).toBe(false);

  const customModelBtn = screen.getByRole("button", {
    name: "Reactor Preheater (External Grey Box Block)",
  });
  fireEvent.click(customModelBtn);
  expect(useStudioStore.getState()).toMatchObject({
    activeCenterTab: "Flowsheet",
    selectedUnitId: "H101",
    inspectorOpen: true,
    activeRightTab: "Calculation Parameters",
  });
  expect(container.textContent).not.toContain("fs.H101.egb");
});
