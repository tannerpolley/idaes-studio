import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { api } from "../../api/http";
import {
  parseRecoveryStage,
  recoveryApi,
  type AdvisorReport,
  type RecoveryReport,
  type RemediationResult,
  type UnitInitResult,
} from "../../api/recovery";
import { StageLadder } from "../../panels/recovery/StageLadder";
import { RecoveryWizard } from "../../panels/recovery/RecoveryWizard";
import { plain, termination } from "../../panels/recovery/labels";
import { setStudio, useStudioStore } from "../../state/studioStore";
import css from "../../panels/recovery/recovery.css?raw";
import advisor from "./fixtures/advisor_report.json";
import converged from "./fixtures/recovery_report_converged.json";
import failed from "./fixtures/recovery_report_failed.json";
import remediation from "./fixtures/remediation_result.json";

const click = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
beforeEach(() => {
  vi.spyOn(window, "confirm").mockReturnValue(false);
  vi.spyOn(recoveryApi, "jobs").mockResolvedValue([]);
  vi.spyOn(recoveryApi, "advise").mockResolvedValue(advisor as AdvisorReport);
});
afterEach(() => {
  cleanup();
  expect(window.confirm).not.toHaveBeenCalled();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  setStudio({ activeJob: null, selectedUnitId: null });
});
async function advise() {
  render(<RecoveryWizard />);
  click("Check Convergence");
  await screen.findByText(advisor.summary);
}
it.each([
  ["hook", "Custom initialization"],
  ["default_initializer", "Default initializer"],
  ["legacy_initialize", "Legacy initializer"],
  ["block_triangularization", "Block triangularization"],
  ["domain_reset_initialize", "Reset invalid guesses and initialized"],
  ["feed_seeded", "Seeded from upstream feed"],
  ["transfer_propagated", "Propagated across property boundary"],
  ["none", "No initialization method"],
] satisfies [UnitInitResult["method"], string][])(
  "shows a readable initialization method for %s",
  (method, label) => {
    const report = structuredClone(converged) as RecoveryReport;
    const stage = report.stages.find((row) => row.id === "unit_initialize")!;
    stage.units[0].method = method;
    stage.summary = method;
    const { container } = render(<StageLadder report={report} />);
    const row = screen.getByText("Initialize equipment").closest("li")!;
    expect(row.querySelector("details")!.textContent).toContain(`· ${label}`);
    container.querySelectorAll("details").forEach((d) => d.remove());
    expect(row.querySelector("p")!.textContent).toBe(label);
    expect(container.textContent).not.toMatch(/\w+_\w+/);
  },
);
it("loads the latest report and focuses the selected equipment from grouped issues", async () => {
  vi.mocked(recoveryApi.jobs).mockResolvedValue([
    { ...failed, status: "failed", failed_stage: "solve", ...failed.evidence },
  ]);
  const report = structuredClone(failed) as RecoveryReport;
  report.stages.find((stage) => stage.scaling)!.scaling!.variables_scaled =
    1230;
  vi.spyOn(recoveryApi, "report").mockResolvedValue(report);
  const node = document.createElement("button");
  node.className = "react-flow__node";
  node.dataset.id = "H101";
  document.body.append(node);
  await advise();
  expect(recoveryApi.jobs).toHaveBeenCalledWith(1);
  await screen.findByText(failed.message);
  expect(screen.getAllByRole("listitem")).toHaveLength(7);
  screen.getByText("✕ Failed");
  screen.getByText("– Not run");
  expect(screen.getByText("Variables scaled:").textContent).toBe(
    "Variables scaled: 1230",
  );
  expect(screen.getByText("Scaled residual:").textContent).toBe(
    "Scaled residual: 0.120",
  );
  screen.getByText("Failed attempt kept for review");
  screen.getByText("Energy imbalance: 12 kW (limit 1 W)");
  click("Heater H101");
  expect(useStudioStore.getState()).toMatchObject({
    selectedUnitId: "H101",
    selectedArcId: null,
  });
  expect(document.activeElement).toBe(node);
  node.remove();
  expect(
    screen
      .getAllByRole("article")
      .map((card) => card.getAttribute("aria-current")),
  ).toEqual(["true", "true"]);
  const copy = document.body.cloneNode(true) as HTMLElement;
  copy.querySelectorAll("details").forEach((d) => d.remove());
  expect(copy.textContent).not.toMatch(
    /\bfs\.|\b[a-z]+_[a-z_]+\b|maxIterations/,
  );
  expect(plain("fs.H101.control_volume at_bound")).not.toMatch(/fs\.|_/);
  expect(termination("locallyInfeasible")).toBe(
    "Solver found the equations locally infeasible",
  );
  expect(termination("unexpected")).toBe("Solver stopped before converging");
});
it("requires inline approval for changes and sends the advice revision, then supports Undo", async () => {
  const apply = vi.spyOn(recoveryApi, "remediate").mockResolvedValue({
    ...remediation,
    run: { ...remediation.run, status: "converged", report: converged },
  } as RemediationResult);
  const rollback = vi.spyOn(recoveryApi, "rollback").mockResolvedValue({
    remediation_id: remediation.remediation_id,
    status: "rolled_back",
    method: "snapshot",
    message: "Restored.",
  });
  await advise();
  click("Raise temperature limit");
  screen.getByText("This changes a specification.");
  click("Cancel");
  click("Rescale heater");
  screen.getByText("A restore point is saved first.");
  expect(apply).not.toHaveBeenCalled();
  click("Apply");
  expect(apply).toHaveBeenCalledWith({
    action: advisor.issues[0].actions[0],
    expected_rev: 7,
    expected_state_seq: 18,
  });
  await screen.findByText("Applied — solved");
  click("Undo");
  expect(rollback).toHaveBeenCalledWith({
    remediation_id: remediation.remediation_id,
  });
  await screen.findByText("Restored.");
});
it.each([
  ["queued", converged, "Applied — solved"],
  ["running", failed, "Applied — still not converged: " + failed.message],
] as const)(
  "tracks a %s remediation solve until the report arrives",
  async (status, report, result) => {
    const job_id = remediation.run.job_id;
    vi.spyOn(recoveryApi, "remediate").mockImplementation(async () => {
      setStudio({ activeJob: { job_id, stage: "recovery:solve" } });
      return {
        ...remediation,
        run: { ...remediation.run, status },
      } as RemediationResult;
    });
    vi.spyOn(recoveryApi, "report").mockResolvedValue({
      ...report,
      job_id,
    } as RecoveryReport);
    await advise();
    click("Rescale heater");
    click("Apply");
    await screen.findByText("Applied — solving…");
    screen.getByText("◐ Running");
    screen.getByRole("button", { name: "Undo" });
    expect(recoveryApi.report).not.toHaveBeenCalled();
    act(() => setStudio({ activeJob: null }));
    await screen.findByText(result);
    expect(recoveryApi.report).toHaveBeenCalledWith(job_id);
    expect(recoveryApi.advise).toHaveBeenCalledTimes(2);
    expect(recoveryApi.advise).toHaveBeenLastCalledWith({ depth: "quick" });
    screen.getByText(report.message);
  },
);

it("shows an applied change without claiming a solve when none was requested", async () => {
  vi.spyOn(recoveryApi, "remediate").mockResolvedValue({
    ...remediation,
    run: null,
  } as RemediationResult);
  await advise();
  click("Rescale heater");
  click("Apply");
  await screen.findByText("Applied");
  screen.getByRole("button", { name: "Undo" });
});

it("keeps Undo when the patch succeeds but the solve cannot start", async () => {
  vi.spyOn(recoveryApi, "remediate").mockResolvedValue({
    ...remediation,
    status: "failed",
    patch: {
      ok: true,
      dry_run: false,
      rev: 7,
      state_seq: 19,
      struct_hash: converged.struct_hash,
    },
    run: null,
    message: "Solver unavailable.",
  } as RemediationResult);
  const rollback = vi.spyOn(recoveryApi, "rollback").mockResolvedValue({
    remediation_id: remediation.remediation_id,
    status: "rolled_back",
    method: "snapshot",
    message: "Restored.",
  });
  await advise();
  click("Rescale heater");
  click("Apply");
  await screen.findByText("Applied — solve did not start: Solver unavailable.");
  click("Undo");
  expect(rollback).toHaveBeenCalledWith({
    remediation_id: remediation.remediation_id,
  });
  await screen.findByText("Restored.");
});

it("refreshes advice after an HTTP conflict and authenticates the request", async () => {
  const fetcher = vi
    .fn()
    .mockResolvedValue(new Response("stale", { status: 409 }));
  vi.stubGlobal("fetch", fetcher);
  sessionStorage.setItem("studio.token", "test-token");
  try {
    await advise();
    click("Rescale heater");
    click("Apply");
    await screen.findByText("Advice is out of date — check again");
    expect(fetcher).toHaveBeenCalledWith(
      "/api/recovery/remediate",
      expect.objectContaining({
        method: "POST",
        headers: expect.objectContaining({
          Authorization: "Bearer test-token",
        }),
      }),
    );
    expect(recoveryApi.advise).toHaveBeenCalledTimes(2);
    expect(recoveryApi.advise).toHaveBeenLastCalledWith({ depth: "quick" });
  } finally {
    sessionStorage.removeItem("studio.token");
  }
});
it("follows live progress and restores a saved starting point only after confirmation", async () => {
  const snapshots = vi.spyOn(api, "snapshots").mockResolvedValue({});
  vi.spyOn(recoveryApi, "run").mockImplementation(async () => {
    setStudio({
      activeJob: {
        job_id: converged.job_id,
        stage: "recovery:unit_initialize:H101",
      },
    });
    return {
      job_id: converged.job_id,
      status: "running",
      report: null,
      run: null,
      error: null,
    };
  });
  vi.spyOn(recoveryApi, "report").mockResolvedValue(
    converged as RecoveryReport,
  );
  render(<RecoveryWizard />);
  click("Recover & Solve");
  await screen.findByText("◐ Running");
  screen.getByText("Reactor Preheater");
  expect(recoveryApi.run).toHaveBeenCalledWith({ wait: false });
  expect(recoveryApi.report).not.toHaveBeenCalled();
  for (const button of screen.getAllByRole("button"))
    expect(button.hasAttribute("disabled")).toBe(true);
  act(() => setStudio({ activeJob: null }));
  await screen.findByText(converged.message);
  expect(screen.getByText("Bound violations:").textContent).toBe(
    "Bound violations: 0",
  );
  expect(recoveryApi.report).toHaveBeenCalledWith(converged.job_id);
  expect(recoveryApi.advise).toHaveBeenCalledWith({ depth: "quick" });
  click("Restore");
  expect(snapshots).not.toHaveBeenCalled();
  click("Confirm restore");
  expect(snapshots).toHaveBeenCalledWith({
    action: "restore",
    name: converged.evidence.pre_snapshot,
  });
  await screen.findByText("Restore point loaded.");
  click("Deep Check");
  await waitFor(() =>
    expect(recoveryApi.advise).toHaveBeenLastCalledWith({ depth: "full" }),
  );
});
it("parses only complete recovery stages", () => {
  expect(parseRecoveryStage("recovery:scale")).toEqual({
    id: "scale",
    unitId: null,
  });
  expect(parseRecoveryStage("recovery:unit_initialize:heater_2")).toEqual({
    id: "unit_initialize",
    unitId: "heater_2",
  });
  for (const stage of [
    "solve",
    "auto:scale",
    "recovery:bad",
    "recovery:scale:",
    "recovery:solve:a:b",
  ])
    expect(parseRecoveryStage(stage)).toBeNull();
});
it("uses only monochrome recovery styles", () => {
  expect(css).not.toMatch(
    /--(?:danger|ok|accent|uc|oc|heat)|#[a-f\d]{3,8}\b|(?:rgb|hsl)a?\(/i,
  );
  for (const [, name] of css.matchAll(/var\(--([\w-]+)/g))
    expect([
      "bg",
      "surface",
      "raised",
      "text",
      "muted",
      "border",
      "mono",
    ]).toContain(name);
});

it("preserves failed solve evidence and distinguishes rejection from an applied change", async () => {
  const apply = vi.spyOn(recoveryApi, "remediate");
  apply.mockResolvedValueOnce({
    ...remediation,
    status: "rejected",
    message: "Limit no longer applies.",
  } as RemediationResult);
  apply.mockResolvedValueOnce({
    ...remediation,
    run: {
      ...remediation.run,
      status: "failed",
      job_id: failed.job_id,
      report: failed,
    },
  } as RemediationResult);
  await advise();
  click("Rescale heater");
  click("Apply");
  await screen.findByText("Not applied: Limit no longer applies.");
  expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  click("Rescale heater");
  click("Apply");
  await screen.findByText("Applied — still not converged: " + failed.message);
  screen.getByRole("button", { name: "Undo" });
  const snapshots = vi.spyOn(api, "snapshots").mockResolvedValue({});
  click("Load failed attempt");
  expect(snapshots).not.toHaveBeenCalled();
  click("Confirm load failed attempt");
  await screen.findByText("Restore point loaded.");
  expect(snapshots).toHaveBeenCalledWith({
    action: "restore",
    name: failed.evidence.failed_snapshot,
  });
});

it("formats only count metrics as integers and renders multi-record or hook unit results cleanly", () => {
  const errSpy = vi.spyOn(console, "error").mockImplementation(() => {});
  const report = structuredClone(converged) as RecoveryReport;
  const scaleStage = report.stages.find((s) => s.id === "scale")!;
  scaleStage.scaling!.condition_before = 3.456e17;
  const initStage = report.stages.find((s) => s.id === "unit_initialize")!;
  initStage.units = [
    { unit_id: "", method: "hook", status: "ok", message: null },
    { unit_id: "F102", method: "none", status: "failed", message: "Initial pass failed" },
    { unit_id: "F102", method: "transfer_propagated", status: "ok", message: "Propagated inlet" },
  ];
  render(<StageLadder report={report} />);
  expect(screen.getByText("Condition before:").textContent).toBe(
    "Condition before: 3.46e+17",
  );
  expect(screen.getByText("Variables scaled:").textContent).toBe(
    "Variables scaled: 26",
  );
  const hookRow = screen.getByText(/Custom initialization/);
  expect(hookRow.textContent?.trim().startsWith("● Done · Custom initialization")).toBe(true);
  expect(hookRow.textContent?.trim().startsWith("·")).toBe(false);
  expect(screen.getByText(/Propagated across property boundary/)).toBeTruthy();
  expect(errSpy).not.toHaveBeenCalled();
});
