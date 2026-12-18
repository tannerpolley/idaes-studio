import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  render,
  screen,
  fireEvent,
  within,
  waitFor,
} from "@testing-library/react";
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
it("disables empty history and retracts the six-tab ribbon", () => {
  const { container } = workstation();
  for (const name of ["Undo", "Redo"])
    expect(screen.getByRole("button", { name }).hasAttribute("disabled")).toBe(
      true,
    );
  const tabs = within(screen.getByRole("tablist", { name: "Simulator" }));
  expect(tabs.getAllByRole("tab")).toHaveLength(6);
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
  expect(center.getAllByRole("tab")).toHaveLength(5);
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

it("prefills solver settings and preserves tuned options when applying", async () => {
  const options = {
    max_iter: 200,
    tol: 1e-10,
    acceptable_tol: 1e-10,
    bound_relax_factor: 1e-10,
    bound_push: 1e-9,
  };
  const patch = vi
    .spyOn(store, "patch")
    .mockResolvedValue({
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
      topology: { solver: { name: "ipopt", options } },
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
    config: { options: { ...options, max_iter: 350 } },
  });
});
it("opens optimization from Sweep Setup", () => {
  const open = vi.spyOn(commands, "openResults").mockImplementation(() => {});
  setStudio({ activeRibbonTab: "Optimization" });
  workstation();
  fireEvent.click(screen.getByRole("button", { name: "Sweep Setup…" }));
  expect(open).toHaveBeenCalledExactlyOnceWith("Optimization");
});
