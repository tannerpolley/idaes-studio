import { explain } from "../../panels/dynamics/model";
import { CenterWorkspace } from "../../shell/CenterWorkspace";
import { LeftRail } from "../../shell/LeftRail";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { dynamics, type Run } from "../../api/dynamics";
import {
  initialState,
  setStudio,
  useStudioStore,
} from "../../state/studioStore";
import { DynamicsPanel } from "../../panels/dynamics/DynamicsPanel";
import { config, run, spec, step } from "./fixture";

beforeEach(() => {
  setStudio({ ...initialState, rev: 1, stateSeq: 2 }, true);
  vi.spyOn(dynamics, "config").mockResolvedValue(config);
  vi.spyOn(dynamics, "snapshots").mockResolvedValue({ snapshots: [] });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
});
function change(name: string, value: string) {
  fireEvent.change(screen.getByLabelText(name), { target: { value } });
}
it("retains trial edits, removes inactive fields and resets to project settings", async () => {
  const panel = render(<DynamicsPanel />);
  await screen.findByLabelText("Control mode");
  expect(screen.getByLabelText("Derivative gain")).toBeTruthy();
  change("Anti-windup", "NONE");
  expect(screen.queryByLabelText("Back calculation gain")).toBeNull();
  change("Anti-windup", "BACK_CALCULATION");
  expect(screen.getByLabelText("Back calculation gain")).toBeTruthy();
  change("Control mode", "PI");
  expect(screen.queryByLabelText("Derivative gain")).toBeNull();
  expect(screen.getByLabelText("Integral gain")).toBeTruthy();
  change("Control mode", "P");
  expect(screen.queryByLabelText("Integral gain")).toBeNull();
  expect(screen.queryByLabelText("Anti-windup")).toBeNull();
  expect(screen.queryByLabelText("Collocation points")).toBeNull();
  change("Discretization", "dae.collocation");
  change("Profile", "ramp");
  panel.unmount();
  render(<DynamicsPanel />);
  await screen.findByLabelText("Ramp end (s)");
  expect(screen.getByLabelText("Collocation points")).toBeTruthy();
  const launch = vi
    .spyOn(dynamics, "step")
    .mockResolvedValue({ ...run, status: "converged" });
  await act(async () => fireEvent.click(screen.getByText("Step Test")));
  expect(launch.mock.calls[0][0].step).toEqual(step);
  expect(launch.mock.calls[0][0].dynamic?.controllers[0]).not.toHaveProperty(
    "gain_i",
  );
  fireEvent.click(screen.getByText("Reset to project config"));
  expect(screen.queryByLabelText("Ramp end (s)")).toBeNull();
  expect(screen.getByLabelText("Derivative gain")).toBeTruthy();
});
it("retains failed samples, hides technical errors and marks stale results", async () => {
  const failure: Run = {
    ...run,
    status: "failed",
    error: {
      code: "BUILD_ERROR",
      message: "Traceback: fs.T_FEED",
      details: {},
    },
  };
  vi.spyOn(dynamics, "run").mockResolvedValue(failure);
  render(<DynamicsPanel />);
  await screen.findByLabelText("Control mode");
  fireEvent.click(screen.getByText("Run Dynamics"));
  await screen.findByText(/Failed · Partial/);
  expect(screen.getAllByRole("table")).toHaveLength(2);
  expect(screen.getByText("308.6")).toBeTruthy();
  expect(screen.getByText(/Units · pending/).dataset.check).toBe("pending");
  expect(screen.getByRole("alert").textContent).not.toMatch(/Traceback|T_FEED/);
  await act(async () => setStudio({ stateSeq: 3 }));
  expect(screen.getByText(/Stale/)).toBeTruthy();
  expect(useStudioStore.getState().dynamics.run).toEqual(failure);
});
it("serializes polls, aborts on unmount and ignores old responses after replacement", async () => {
  vi.useFakeTimers();
  let resolve!: (run: Run) => void;
  const poll = vi
    .spyOn(dynamics, "trajectory")
    .mockImplementationOnce(() => new Promise((r) => (resolve = r)))
    .mockResolvedValue({ ...run, run_id: "two", status: "converged" });
  setStudio({ dynamics: { run } });
  const panel = render(<DynamicsPanel />);
  const tick = (ms: number) =>
    act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  await tick(1500);
  expect(poll).toHaveBeenCalledTimes(1);
  panel.unmount();
  expect(poll.mock.calls[0][1]?.aborted).toBe(true);
  setStudio({ dynamics: { run: { ...run, run_id: "two" }, trial: spec } });
  render(<DynamicsPanel />);
  await tick(300);
  await act(async () => resolve({ ...run, status: "failed" }));
  await tick(1200);
  expect(poll).toHaveBeenCalledTimes(2);
  expect(screen.getByText(/Converged/)).toBeTruthy();
  expect(useStudioStore.getState().dynamics.run?.run_id).toBe("two");
});
it("offers the portable document without a project plan", async () => {
  vi.mocked(dynamics.config).mockResolvedValue({ ...config, dynamic: null });
  render(<DynamicsPanel />);
  const link = await screen.findByText("Download template YAML");
  expect(link.getAttribute("href")).toContain(
    encodeURIComponent(config.template_yaml),
  );
  expect((screen.getByText("Run Dynamics") as HTMLButtonElement).disabled).toBe(
    true,
  );
});
it("opens the simulation tab from the rail without replacing the canvas or drawer", async () => {
  setStudio({
    projection: {
      rev: 1,
      state_seq: 2,
      struct_hash: "tank",
      mode: "simulate",
      dof: 0,
    },
    leftRailTab: "Snapshots",
    leftRailOpen: true,
  });
  render(
    <>
      <LeftRail panels={{}} />
      <CenterWorkspace panels={{}}>
        <input aria-label="Canvas" />
      </CenterWorkspace>
    </>,
  );
  const canvas = screen.getByLabelText("Canvas");
  fireEvent.click(screen.getByRole("button", { name: "Dynamics" }));
  await screen.findByLabelText("Control mode");
  expect(
    screen.getByRole("tab", { name: "Dynamics" }).getAttribute("aria-selected"),
  ).toBe("true");
  expect(useStudioStore.getState()).toMatchObject({
    leftRailOpen: true,
    leftRailTab: "Snapshots",
  });
  fireEvent.click(screen.getByRole("tab", { name: "Flowsheet" }));
  expect(screen.getByLabelText("Canvas")).toBe(canvas);
});
it("reports the intermediate degrees of freedom and distinguishes missing measurements from failed balances", async () => {
  setStudio({
    dynamics: {
      run: {
        ...run,
        status: "failed",
        checks: {
          steady_dof: 0,
          plant_dof: 6,
          controller_dof: 8,
          grid_dof: 0,
          units_ok: true,
          bounds_ok: true,
          residuals_ok: true,
          material_ok: true,
          energy_ok: false,
          max_raw_residual: 0,
          max_relative_residual: 0,
          worst_equation: null,
          max_material_mol_s: null,
          max_energy_w: 1,
        },
      },
    },
  });
  render(<DynamicsPanel />);
  await screen.findByLabelText("Control mode");
  expect(screen.getByText(/DOF 0 → 6 → 8 → 0/).dataset.check).toBe("pass");
  expect(screen.getByText(/Material balance/).dataset.check).toBe("pending");
  expect(screen.getByText(/Energy balance/).dataset.check).toBe("fail");
});

it("retries dropped connections but stops on a rejected run and keeps samples", async () => {
  vi.useFakeTimers();
  const error = {
    code: "VALIDATION_ERROR",
    message: "Unknown run",
    details: {},
  };
  const poll = vi
    .spyOn(dynamics, "trajectory")
    .mockRejectedValueOnce(new TypeError("offline"))
    .mockRejectedValue(error);
  setStudio({ dynamics: { run } });
  render(<DynamicsPanel />);
  const tick = (ms: number) =>
    act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  await tick(300);
  expect(screen.getByRole("alert").textContent).toMatch(/Retrying/);
  expect((screen.getByText("Run Dynamics") as HTMLButtonElement).disabled).toBe(
    true,
  );
  await tick(300);
  expect(screen.getByRole("alert").textContent).toBe("Unknown run");
  expect(useStudioStore.getState().dynamics.run).toEqual({
    ...run,
    status: "failed",
    error,
  });
  expect(screen.getByText("308.6")).toBeTruthy();
  for (const action of ["Run Dynamics", "Preview Seed", "Step Test"])
    expect((screen.getByText(action) as HTMLButtonElement).disabled).toBe(
      false,
    );
  await tick(1500);
  expect(poll).toHaveBeenCalledTimes(2);
});

it.each([
  "fs.tank.control_volume.properties_out[20.0].conc_mol_comp[NaOH]",
  "fs.T_FEED.properties[0.0].temperature",
  "properties[0.0]",
  "tank_unit",
])("keeps internal paths out of errors for %s", (path) => {
  const text = explain({ code: "BUILD_ERROR", message: "Invalid " + path });
  expect(text).toMatch(/Check the steady state/);
  expect(text).not.toMatch(/properties\[0|conc_mol_comp|Na Oh|fs\.|_unit/);
});
