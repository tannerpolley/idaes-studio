import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { WorkspaceLayout } from "../../shell/WorkspaceLayout";
import * as commands from "../../state/commands";
import {
  initialState,
  setStudio,
  useStudioStore,
  type LastSolve,
  type StudioState,
} from "../../state/studioStore";

const state = useStudioStore.getState;
const projection = {
  rev: 1,
  state_seq: 1,
  struct_hash: "abc",
  dof: 0,
  topology: {
    units: {
      T_FEED: { type_id: "Feed", ports: ["outlet"] },
      H101: { type_id: "Heater", ports: ["inlet", "outlet"] },
    },
    arcs: { a01: { source: "fs.T_FEED.outlet", destination: "fs.H101.inlet" } },
  },
};
const converged: LastSolve = {
  kind: "solve",
  status: "converged",
  rev: 1,
  iterations: 5,
  termination: null,
  primalInfeasibility: 5.8e-13,
  iterateRecovered: false,
  seconds: 5.3,
  message: null,
};
function mount(change: Partial<StudioState> = {}) {
  setStudio({ projection, rev: 1, ...change });
  return render(
    <WorkspaceLayout>
      <input aria-label="Editing" />
      <div aria-label="Notes" contentEditable suppressContentEditableWarning />
    </WorkspaceLayout>,
  );
}
const workspace = () => document.querySelector<HTMLElement>(".workspace")!;
const strip = () => document.querySelector<HTMLElement>(".status-strip")!;
const press = (key: string, target: Element | Document = document, more = {}) =>
  fireEvent.keyDown(target, { key, ...more });

beforeEach(() => localStorage.clear());
afterEach(() => {
  cleanup();
  setStudio(initialState, true);
  vi.restoreAllMocks();
  localStorage.clear();
});

describe("keyboard", () => {
  it("saves a snapshot from inside a field and keeps the browser out of it", () => {
    const save = vi
      .spyOn(commands, "saveSnapshot")
      .mockResolvedValue(undefined);
    mount();
    // fireEvent returns false when the default action was prevented.
    const field = screen.getByLabelText("Editing");
    expect(press("s", field, { ctrlKey: true })).toBe(false);
    expect(press("s", field, { metaKey: true })).toBe(false);
    expect(save).toHaveBeenCalledTimes(2);
    act(() => setStudio({ pendingAction: "Undoing…" }));
    expect(press("s", field, { ctrlKey: true })).toBe(false);
    expect(save).toHaveBeenCalledTimes(2);
  });

  it("jumps to equipment, streams, views and commands", () => {
    const solve = vi.spyOn(commands, "solve").mockResolvedValue(undefined);
    mount({ activeCenterTab: "Stream Table", inspectorOpen: false });
    const jump = (query: string) => {
      press("k", screen.getByLabelText("Editing"), { ctrlKey: true });
      const input = screen.getByRole("combobox", { name: /^Search commands/ });
      expect(document.activeElement).toBe(input);
      fireEvent.change(input, { target: { value: query } });
      return input;
    };
    press("Enter", jump("reactor pre"));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(state()).toMatchObject({
      activeCenterTab: "Flowsheet",
      selectedUnitId: "H101",
      inspectorOpen: true,
    });

    // The stream leaving this feed matches through its route, listed after it.
    let input = jump("toluene feed");
    expect(
      screen.getByRole("dialog").querySelector('[aria-selected="true"]')
        ?.textContent,
    ).toContain("Equipment");
    press("ArrowDown", input);
    press("Enter", input);
    expect(state().selectedArcId).toBe("a01");

    press("Enter", jump("economics"));
    expect(state().activeCenterTab).toBe("economics");
    press("Enter", jump("solve flow"));
    expect(solve).toHaveBeenCalledTimes(1);

    input = jump("nothing like this");
    expect(screen.getByText("No matches")).toBeTruthy();
    press("Enter", input);
    press("Escape", input);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("opens shortcuts with ? but leaves ? alone while typing", () => {
    mount();
    for (const name of ["Editing", "Notes", "Unit System"])
      expect(press("?", screen.getByLabelText(name))).toBe(true);
    expect(screen.queryByRole("dialog")).toBeNull();
    press("?");
    const text = screen.getByRole("dialog", {
      name: "Keyboard Shortcuts",
    }).textContent;
    for (const key of ["Ctrl+S", "Ctrl+K", "?"]) expect(text).toContain(key);
  });

  it("moves through the menu bar with arrows, Home, End and Escape", () => {
    mount();
    const top = (name: string) => screen.getByRole("menuitem", { name });
    const focused = () =>
      document.activeElement!.getAttribute("aria-label") ??
      document.activeElement!.textContent;
    const key = (name: string) => press(name, document.activeElement!);
    top("File").focus();
    key("ArrowLeft");
    expect(focused()).toBe("Help");
    key("Home");
    expect(focused()).toBe("File");
    key("End");
    expect(focused()).toBe("Help");
    key("ArrowRight");
    key("ArrowDown");
    expect(focused()).toBe("Open Example…");
    key("ArrowUp");
    expect(focused()).toBe("Export Model Script");
    key("ArrowDown");
    expect(focused()).toBe("Open Example…");
    key("End");
    expect(focused()).toBe("Export Model Script");
    // Undo and Redo are disabled, so Edit starts at its first usable item.
    key("ArrowRight");
    expect(screen.getByRole("menu", { name: "Edit" })).toBeTruthy();
    expect(focused()).toBe("Delete Selection");
    key("Escape");
    expect(screen.queryByRole("menu")).toBeNull();
    expect(focused()).toBe("Edit");
  });
});

it("names the project and closes its menu on Escape or an outside click", () => {
  mount({ projectName: "Hydrogen Loop" });
  const menu = document.querySelector<HTMLDetailsElement>(".project")!;
  const summary = menu.querySelector("summary")!;
  expect(summary.textContent).toBe("Hydrogen Loop");
  menu.open = true;
  fireEvent.click(within(menu).getByText("Project Files").parentElement!);
  expect(menu.open).toBe(true);
  press("Escape");
  expect(menu.open).toBe(false);
  expect(document.activeElement).toBe(summary);
  menu.open = true;
  fireEvent.pointerDown(document.body);
  expect(menu.open).toBe(false);
});

it("blocks every way to run an empty flowsheet", () => {
  const solve = vi.spyOn(commands, "solve").mockResolvedValue(undefined);
  mount({
    activeRibbonTab: "Simulation",
    projection: { ...projection, topology: { units: {}, arcs: {} } },
  });
  expect(document.querySelector(".dof")!.textContent).toBe("Empty flowsheet");
  const run = screen.getByRole<HTMLButtonElement>("button", { name: "Run" });
  const ribbon = screen.getByRole<HTMLButtonElement>("button", {
    name: "Solve Flowsheet",
  });
  expect([run.disabled, ribbon.disabled]).toEqual([true, true]);
  expect(press("F5")).toBe(false);
  expect(solve).not.toHaveBeenCalled();
  act(() => setStudio({ projection }));
  expect([run.disabled, ribbon.disabled]).toEqual([false, false]);
  press("F5");
  expect(solve).toHaveBeenCalledTimes(1);
});

it("shows the pending action and blocks repeats until it ends", () => {
  mount({ undoDepth: 2 });
  const undo = screen.getByRole<HTMLButtonElement>("button", { name: "Undo" });
  expect(undo.disabled).toBe(false);
  act(() => setStudio({ pendingAction: "Undoing…" }));
  expect(undo.disabled).toBe(true);
  expect(undo.querySelector(".spin")).toBeTruthy();
  act(() => setStudio({ pendingAction: "Reloading workspace…" }));
  expect(undo.querySelector(".spin")).toBeNull();
  expect(document.querySelector(".project .spin")).toBeTruthy();
});

describe("status strip", () => {
  const draft = { fixed: true, value: "2", lb: "", ub: "" };
  it("reports only the highest-priority state", () => {
    // Every state at once; each step clears the one on top.
    mount({
      pendingAction: "Undoing…",
      activeJob: { job_id: "j", stage: "primary" },
      iterations: [{ iter: 12, obj: 0, inf_pr: 3.2e-4, inf_du: 0 }],
      lastSolve: { ...converged, status: "failed" },
      specDrafts: { a: draft, b: draft, c: draft },
    });
    const text = () => strip().textContent;
    expect(text()).toBe("Undoing…");
    expect(within(strip()).queryByRole("button")).toBeNull();
    act(() => setStudio({ pendingAction: null }));
    expect(text()).toBe("Solving · iteration 12 · error 3e-4");
    act(() => setStudio({ activeJob: null }));
    expect(text()).toBe("Did not converge: values shown are not a solution");
    act(() => setStudio({ lastSolve: converged, resultsRev: 1, rev: 2 }));
    expect(text()).toBe("Results out of date: edited since last solve");
    act(() => setStudio({ resultsRev: 2 }));
    expect(text()).toBe("3 uncommitted edits");
    act(() => setStudio({ specDrafts: { a: draft } }));
    expect(text()).toBe("1 uncommitted edit");
    act(() => setStudio({ specDrafts: {} }));
    expect(text()).toBe("Converged · 5 iterations · primal infeasibility 5.8e-13 · 5.3 s");
    act(() => setStudio({ lastSolve: null }));
    expect(text()).toBe("");
  });

  it("asks for a new solve once the model changes after a failure", () => {
    mount({ lastSolve: { ...converged, status: "infeasible" }, rev: 2 });
    expect(strip().textContent).toBe(
      "Results out of date: edited since last solve",
    );
  });

  it("opens the place that resolves each state", () => {
    const solve = vi.spyOn(commands, "solve").mockResolvedValue(undefined);
    mount({ activeJob: { job_id: "j", stage: "primary" } });
    const click = () => fireEvent.click(within(strip()).getByRole("button"));
    click();
    expect(state()).toMatchObject({
      bottomDrawerOpen: true,
      activeBottomTab: "Solver",
    });
    const failed: LastSolve = { ...converged, status: "failed" };
    act(() => setStudio({ activeJob: null, lastSolve: failed }));
    click();
    expect(state().activeResultSection).toBe("Diagnostics");
    act(() => setStudio({ lastSolve: converged, resultsRev: 1, rev: 2 }));
    click();
    expect(solve).toHaveBeenCalledTimes(1);
    act(() =>
      setStudio({
        resultsRev: 2,
        specDrafts: { a: draft },
        inspectorOpen: false,
        activeRightTab: "General",
      }),
    );
    click();
    expect(state()).toMatchObject({
      activeCenterTab: "Flowsheet",
      inspectorOpen: true,
      activeRightTab: "Calculation Parameters",
    });
    act(() => setStudio({ specDrafts: {} }));
    click();
    expect(state().activeResultSection).toBe("Summary Report");
  });
});

describe("toast", () => {
  it("offers the error's action, then falls back to the waiting notice", () => {
    mount({
      error: "1 specification is missing",
      errorAction: "diagnostics",
      notice: { text: "Snapshot saved" },
    });
    const alert = screen.getByRole("alert");
    expect(alert.textContent).toContain("1 specification is missing");
    expect(screen.queryByText("Snapshot saved")).toBeNull();
    fireEvent.click(
      within(alert).getByRole("button", { name: "Open Diagnostics" }),
    );
    expect(state()).toMatchObject({
      error: null,
      activeCenterTab: "Results & Reports",
      activeResultSection: "Diagnostics",
    });
    expect(screen.queryByRole("alert")).toBeNull();
    screen.getByText("Snapshot saved");
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(document.querySelector(".toast")).toBeNull();
  });

  it("never shows a raw server response", () => {
    mount({
      error: '422 {"error":{"code":"BAD","message":"Value is too large"}}',
    });
    expect(screen.getByRole("alert").textContent).toBe("Value is too large");
  });
});

describe("panels", () => {
  it("toggles the ribbon from its active tab and remembers the choice", () => {
    mount();
    const tab = (name: string) =>
      within(screen.getByRole("tablist", { name: "Simulator" })).getByRole(
        "tab",
        { name },
      );
    const ribbon = () => [
      workspace().dataset.ribbon,
      localStorage.getItem("studio.ribbonCollapsed"),
    ];
    fireEvent.click(tab("Flowsheet"));
    expect(ribbon()).toEqual(["collapsed", "true"]);
    fireEvent.click(tab("Results"));
    expect(ribbon()).toEqual(["expanded", "false"]);
    expect(screen.getByRole("tabpanel", { name: "Results" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Collapse Ribbon" }));
    expect(ribbon()).toEqual(["collapsed", "true"]);
  });

  it("remembers the left rail", () => {
    mount();
    fireEvent.click(screen.getByRole("button", { name: "Palette" }));
    expect(localStorage.getItem("studio.leftRailOpen")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "Close drawer" }));
    expect(state().leftRailOpen).toBe(false);
    expect(localStorage.getItem("studio.leftRailOpen")).toBe("false");
  });

  it("hides the inspector on request and on views that need the width", () => {
    mount();
    const inspector = () => workspace().dataset.inspector;
    const toggle = screen.getByRole<HTMLButtonElement>("button", {
      name: "Toggle inspector",
    });
    const view = (name: string) =>
      fireEvent.click(
        within(screen.getByRole("tablist", { name: "Workspace" })).getByRole(
          "tab",
          { name },
        ),
      );
    for (const name of ["Examples", "Compounds & Thermodynamics"]) {
      view(name);
      expect([inspector(), toggle.disabled]).toEqual(["closed", true]);
    }
    act(() => setStudio({ activeCenterTab: "economics" }));
    expect(inspector()).toBe("closed");
    view("Flowsheet");
    expect(inspector()).toBe("open");
    fireEvent.click(toggle);
    expect(inspector()).toBe("closed");
    expect(localStorage.getItem("studio.inspectorOpen")).toBe("false");
  });

  it("shortens inspector tabs but keeps their full accessible names", () => {
    mount();
    const tabs = within(
      screen.getByRole("navigation", { name: "Property Editor" }),
    ).getAllByRole("button");
    expect(tabs.map((t) => t.textContent)).toEqual([
      "General",
      "Connections",
      "Parameters",
      "Streams",
      "Results",
    ]);
    expect(tabs.map((t) => t.getAttribute("aria-label"))).toEqual([
      "General",
      "Connections",
      "Calculation Parameters",
      "Inlet / Outlet Streams",
      "Thermal & Results",
    ]);
  });

  it("keeps workspace tabs outside main, in command, menu, ribbon order", () => {
    mount();
    const tabs = screen.getByRole("tablist", { name: "Workspace" });
    expect(tabs.closest("main")).toBeNull();
    expect(
      Array.from(workspace().children, (e) => e.className).slice(0, 3),
    ).toEqual(["command", "menubar", "ribbon"]);
  });
});
