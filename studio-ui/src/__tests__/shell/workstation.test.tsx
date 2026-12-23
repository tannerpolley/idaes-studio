import { afterEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  render,
  screen,
  fireEvent,
  within,
  waitFor,
} from "@testing-library/react";
import type { JsonValue } from "../../api/contracts";
import { WorkspaceLayout } from "../../shell/WorkspaceLayout";
import { initialState, menus, setStudio } from "../../state/studioStore";
import * as store from "../../state/studioStore";
import * as commands from "../../state/commands";

afterEach(() => {
  cleanup();
  setStudio(initialState, true);
  vi.restoreAllMocks();
});
function workstation() {
  setStudio({
    projection: { rev: 1, state_seq: 1, struct_hash: "abc", dof: 0 },
  });
  return render(
    <WorkspaceLayout>
      <input aria-label="Editing" />
    </WorkspaceLayout>,
  );
}
it("mounts only the open menu and dismisses it on Escape or outside click", () => {
  workstation();
  for (const name of menus) {
    expect(screen.queryByRole("menu", { hidden: true })).toBeNull();
    fireEvent.click(screen.getByRole("menuitem", { name }));
    expect(screen.getByRole("menu", { name })).toBeTruthy();
    fireEvent.keyDown(document, { key: "Escape" });
  }
  fireEvent.click(screen.getByText("Help"));
  fireEvent.click(document.body);
  expect(screen.queryByText("Keyboard Shortcuts")).toBeNull();
});
it("respects history depth, editing focus and shortcut direction", async () => {
  const undo = vi
    .spyOn(commands, "undo")
    .mockResolvedValue({} as Awaited<ReturnType<typeof commands.undo>>);
  const redo = vi
    .spyOn(commands, "redo")
    .mockImplementation(undo.getMockImplementation()!);
  setStudio({ undoDepth: 1, redoDepth: 2 });
  workstation();
  for (const name of ["Undo", "Redo"]) {
    fireEvent.click(screen.getByText("Edit"));
    fireEvent.click(screen.getByRole("menuitem", { name }));
  }
  fireEvent.keyDown(screen.getByLabelText("Editing"), {
    key: "z",
    ctrlKey: true,
  });
  fireEvent.keyDown(document, { key: "Z", ctrlKey: true, shiftKey: true });
  fireEvent.keyDown(document, { key: "y", ctrlKey: true });
  await waitFor(() => expect(redo).toHaveBeenCalledTimes(3));
  expect(undo).toHaveBeenCalledTimes(1);
});
it("disables empty history and retracts the seven-tab ribbon", () => {
  const { container } = workstation();
  for (const name of ["Undo", "Redo"])
    expect(screen.getByRole("button", { name }).hasAttribute("disabled")).toBe(
      true,
    );
  const tabs = within(screen.getByRole("tablist", { name: "Simulator" }));
  expect(tabs.getAllByRole("tab").map((tab) => tab.textContent)).toEqual([
    "Flowsheet",
    "Setup",
    "Initialization",
    "Simulation",
    "Optimization",
    "Results",
    "AI Assistant",
  ]);
  fireEvent.click(tabs.getByRole("button", { name: "Collapse Ribbon" }));
  expect(container.firstElementChild?.getAttribute("data-ribbon")).toBe(
    "collapsed",
  );
  expect(screen.queryByText("Auto Arrange")).toBeNull();
});

it("routes F5 and Delete to workstation commands outside text editing", () => {
  const solve = vi.spyOn(commands, "solve").mockResolvedValue(undefined);
  const canvas = vi
    .spyOn(commands, "requestCanvas")
    .mockImplementation(() => {});
  workstation();
  for (const key of ["F5", "Delete"]) {
    fireEvent.keyDown(screen.getByLabelText("Editing"), { key });
    fireEvent.keyDown(screen.getByLabelText("Unit System"), { key });
    fireEvent.keyDown(document, { key });
  }
  expect(solve).toHaveBeenCalledTimes(1);
  expect(canvas).toHaveBeenCalledExactlyOnceWith("delete");
});
it("opens help without leaving the menu mounted", () => {
  workstation();
  fireEvent.click(screen.getByText("Help"));
  fireEvent.click(screen.getByText("Keyboard Shortcuts"));
  expect(screen.queryByRole("menu")).toBeNull();
  expect(screen.getByRole("dialog").textContent).toContain("Ctrl+Shift+Z");
  fireEvent.keyDown(document, { key: "Escape" });
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("opens the fifth workspace tab from File, View and the Flowsheet ribbon", () => {
  workstation();
  const center = within(screen.getByRole("tablist", { name: "Workspace" }));
  expect(center.getAllByRole("tab")).toHaveLength(6);
  expect(screen.getAllByRole("menuitem")).toHaveLength(7);
  const examples = center.getByRole("tab", { name: "Examples" });
  expect(center.getAllByRole("tab")[4]).toBe(examples);
  for (const [menu, name] of [
    ["File", "Open Example…"],
    ["View", "Examples"],
  ]) {
    fireEvent.click(screen.getByRole("menuitem", { name: menu }));
    const items = within(screen.getByRole("menu", { name: menu }));
    const item = items.getByRole("menuitem", { name });
    if (menu === "File") expect(items.getAllByRole("menuitem")[0]).toBe(item);
    fireEvent.click(item);
    expect(examples.getAttribute("aria-selected")).toBe("true");
    fireEvent.click(center.getByRole("tab", { name: "Flowsheet" }));
  }
  fireEvent.click(screen.getByRole("button", { name: "Examples" }));
  expect(examples.getAttribute("aria-selected")).toBe("true");
});

it.each<JsonValue>([
  {
    name: "ipopt",
    options: { max_iter: 200, tol: 1e-10, bound_relax_factor: 1e-10 },
  },
  { max_iter: 200, tol: 1e-4, options: { tol: 1e-10 } },
])("prefills solver settings and sends only the edited fields", async (solver) => {
  const patch = vi.spyOn(store, "patch").mockResolvedValue({
    ok: true,
    dry_run: false,
    rev: 2,
    state_seq: 2,
    struct_hash: "abc",
  });
  setStudio({
    activeRibbonTab: "Setup",
    projection: {
      rev: 1,
      state_seq: 1,
      struct_hash: "abc",
      dof: 0,
      topology: { solver },
    },
  });
  render(
    <WorkspaceLayout>
      <div />
    </WorkspaceLayout>,
  );
  fireEvent.click(screen.getByText("Solver Settings"));
  const iterations = screen.getByLabelText<HTMLInputElement>("Max Iterations");
  expect(iterations.valueAsNumber).toBe(200);
  expect(
    screen.getByLabelText<HTMLInputElement>("Tolerance").valueAsNumber,
  ).toBe(1e-10);
  fireEvent.change(iterations, { target: { value: "350" } });
  fireEvent.click(screen.getByText("Apply"));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(patch).toHaveBeenCalledExactlyOnceWith({
    op: "update_solver_config",
    config: { max_iter: 350, tol: 1e-10 },
  });
});
it("opens optimization from Sweep Setup", () => {
  const open = vi.spyOn(commands, "openResults").mockImplementation(() => {});
  setStudio({ activeRibbonTab: "Optimization" });
  workstation();
  fireEvent.click(screen.getByRole("button", { name: "Sweep Setup…" }));
  expect(open).toHaveBeenCalledExactlyOnceWith("Optimization");
});

it("initializes only the selected equipment and stops offering a run when selection clears", () => {
  const initialize = vi
    .spyOn(commands, "initialize")
    .mockResolvedValue(undefined);
  workstation();
  fireEvent.click(screen.getByRole("tab", { name: "Initialization" }));
  const option = screen.getByRole<HTMLOptionElement>("option", {
    name: "Selected Equipment",
  });
  const run = screen.getByRole<HTMLButtonElement>("button", {
    name: "Initialize",
  });
  expect(option.disabled).toBe(true);
  fireEvent.click(run);
  expect(initialize).toHaveBeenCalledWith({
    strategy: "auto",
    targets: undefined,
  });
  act(() => setStudio({ selectedUnitId: "H101" }));
  expect(option.disabled).toBe(false);
  fireEvent.change(screen.getByLabelText("Method"), {
    target: { value: "sequential" },
  });
  fireEvent.change(screen.getByLabelText("Scope"), {
    target: { value: "selected" },
  });
  fireEvent.click(run);
  expect(initialize).toHaveBeenLastCalledWith({
    strategy: "sequential",
    targets: ["fs.H101"],
  });
  act(() =>
    setStudio({
      multiSelection: { units: ["M101", "H101"], arcs: [], energy: [] },
    }),
  );
  expect(option.disabled).toBe(false);
  fireEvent.click(run);
  expect(initialize).toHaveBeenLastCalledWith({
    strategy: "sequential",
    targets: ["fs.M101", "fs.H101"],
  });
  act(() => setStudio({ multiSelection: null }));
  expect(run.disabled).toBe(true);
  fireEvent.click(screen.getByRole("tab", { name: "Simulation" }));
  expect(screen.queryByRole("button", { name: "Initialize" })).toBeNull();
});

it("checks conditioning and runs recovery from the initialization ribbon", () => {
  const check = vi
    .spyOn(commands, "runDiagnostics")
    .mockResolvedValue(undefined);
  const direct = vi
    .spyOn(commands, "solveFromCurrentPoint")
    .mockResolvedValue(undefined);
  const continuation = vi
    .spyOn(commands, "continuationSolve")
    .mockResolvedValue(undefined);
  const name = "fs.T_FEED.properties[0.0].temperature";
  workstation();
  act(() =>
    setStudio({
      activeRibbonTab: "Initialization",
      projection: {
        rev: 1,
        state_seq: 1,
        struct_hash: "abc",
        dof: 0,
        variables: [
          { name: "fs.H101.pressure", fixed: true, value: 120000, units: "Pa" },
          { name, fixed: true, value: 300, units: "K" },
          { name: "fs.M101.temperature", fixed: false, value: 350, units: "K" },
        ],
      },
    }),
  );
  fireEvent.click(screen.getByText("Check Conditioning"));
  expect(check).toHaveBeenCalledExactlyOnceWith(["svd", "jacobian_cond"]);
  fireEvent.click(screen.getByText("Solve from Current Point"));
  expect(direct).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByText("Continuation Solve…"));
  const modal = within(screen.getByRole("dialog"));
  expect(modal.getAllByRole("option").map((o) => o.textContent)).toEqual([
    "Reactor Preheater · Pressure",
    "Toluene Feed · Temperature",
  ]);
  fireEvent.change(modal.getByLabelText("Specified Variable"), {
    target: { value: name },
  });
  expect(modal.getByText("300 K")).toBeTruthy();
  const run = modal.getByRole<HTMLButtonElement>("button", {
    name: "Run Continuation",
  });
  expect(run.disabled).toBe(true);
  fireEvent.change(modal.getByLabelText("Target Value"), {
    target: { value: "325" },
  });
  const step = modal.getByLabelText("Initial Step Size");
  for (const value of ["0", "1.1"]) {
    fireEvent.change(step, { target: { value } });
    expect(run.disabled).toBe(true);
  }
  fireEvent.change(step, { target: { value: "0.25" } });
  fireEvent.click(run);
  expect(continuation).toHaveBeenCalledExactlyOnceWith({
    variable: name,
    target: 325,
    stepInit: 0.25,
  });
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("opens equation and variable reports and enables deletion for a group of streams", () => {
  workstation();
  const remove = screen.getByRole<HTMLButtonElement>("button", {
    name: "Delete Selection",
  });
  expect(remove.disabled).toBe(true);
  act(() =>
    setStudio({
      multiSelection: { units: [], arcs: ["a01", "a02"], energy: [] },
    }),
  );
  expect(remove.disabled).toBe(false);
  fireEvent.click(screen.getByRole("tab", { name: "Results" }));
  for (const name of ["Equations", "Variables"]) {
    fireEvent.click(
      within(screen.getByRole("tabpanel", { name: "Results" })).getByRole(
        "button",
        { name },
      ),
    );
    expect(store.useStudioStore.getState()).toMatchObject({
      activeCenterTab: "Results & Reports",
      activeResultSection: name,
    });
  }
});

it("prioritizes process specifications and omits internal parameters and dimensionless units", () => {
  workstation();
  const temperature = "fs.T_FEED.properties[0.0].temperature";
  const ratio = "fs.M101.ratio";
  act(() =>
    setStudio({
      activeRibbonTab: "Initialization",
      projection: {
        rev: 1,
        state_seq: 1,
        struct_hash: "abc",
        dof: 0,
        variables: [
          {
            name: "fs.gas.PR_kappa[benzene,benzene]",
            fixed: true,
            value: 0,
            units: "1",
          },
          { name: ratio, fixed: true, value: 0, units: "dimensionless" },
          { name: temperature, fixed: true, value: 300, units: "K" },
        ],
      },
    }),
  );
  fireEvent.click(screen.getByText("Continuation Solve…"));
  const modal = within(screen.getByRole("dialog"));
  const select = modal.getByLabelText<HTMLSelectElement>("Specified Variable");
  expect(Array.from(select.options, (option) => option.value)).toEqual([
    temperature,
    ratio,
  ]);
  expect(select.value).toBe(temperature);
  fireEvent.change(select, { target: { value: ratio } });
  expect(modal.getByRole("status").textContent).toBe("0");
});

it("only enables ribbon deletion when equipment or streams are selected", () => {
  workstation();
  const remove = screen.getByRole<HTMLButtonElement>("button", {
    name: "Delete Selection",
  });
  act(() => setStudio({ selectedEnergyId: "H101.heat_duty" }));
  expect(remove.disabled).toBe(true);
  const energy = ["H101.heat_duty", "P1.work"];
  act(() => setStudio({ multiSelection: { units: [], arcs: [], energy } }));
  expect(remove.disabled).toBe(true);
  act(() =>
    setStudio({ multiSelection: { units: [], arcs: ["a01"], energy } }),
  );
  expect(remove.disabled).toBe(false);
  expect(screen.getByText("1 Stream · 2 Energy Selected")).toBeTruthy();
});
