import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import type { SnapshotManageInput, SnapshotMeta } from "../../api/contracts";
import { api } from "../../api/http";
import SnapshotsPanel from "../../panels/SnapshotsPanel";
import {
  initialState,
  setStudio,
  useStudioStore,
} from "../../state/studioStore";

const projection = { rev: 1, state_seq: 1, struct_hash: "abc", dof: 0 };
const meta = (name: string, extra: Partial<SnapshotMeta> = {}) => ({
  name,
  actor: "human",
  rev: 1,
  state_seq: 1,
  struct_hash: "abc",
  timestamp: "2026-03-04T15:06:07.123456+00:00",
  ...extra,
});
let saved: SnapshotMeta[];
let calls: SnapshotManageInput[];
const sent = (action: string) => calls.filter((c) => c.action === action);
const entry = (name: string) =>
  within(
    screen
      .getAllByText(name)
      .map((el) => el.closest<HTMLElement>(".entry"))
      .find(Boolean)!,
  );

beforeEach(() => {
  calls = [];
  saved = [
    meta("baseline", {
      specs: [{ target: "a" }, { target: "b" }],
      solve_summary: { status: "converged", iterations: 5, objective: 4.25 },
    }),
    meta("trial"),
  ];
  setStudio({ ...initialState, projection, rev: 1, stateSeq: 1 }, true);
  vi.stubGlobal(
    "confirm",
    vi.fn(() => true),
  );
  vi.spyOn(api, "snapshots").mockImplementation(async (body) => {
    calls.push(body);
    if (body.action === "save") saved = [meta(body.name!), ...saved];
    if (body.action === "delete")
      saved = saved.filter((s) => s.name !== body.name);
    return body.action === "list"
      ? { snapshots: saved }
      : { snapshots: [], diff: [] };
  });
  vi.spyOn(api, "model").mockResolvedValue(projection);
  vi.spyOn(api, "manifest").mockResolvedValue({ rev: 1, struct_hash: "abc" });
  vi.spyOn(api, "status").mockResolvedValue({
    rev: 1,
    state_seq: 1,
    undo_depth: 0,
    redo_depth: 0,
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  setStudio(initialState, true);
});

it("shows a readable time, the specification count and the solve result", async () => {
  render(<SnapshotsPanel />);
  await screen.findByText("Converged · 5 iterations · objective 4.25");
  const text = document.body.textContent!;
  expect(text).toContain("2 specifications");
  expect(text).toContain("2026");
  expect(text).not.toMatch(/T15:06|123456|\+00:00/);
  expect(
    entry("Trial").queryByText(/Converged|specification|objective/),
  ).toBeNull();
});

it("deletes only after an inline confirmation", async () => {
  render(<SnapshotsPanel />);
  await screen.findByText("Restore", { selector: ".entry:last-child button" });
  fireEvent.click(entry("Trial").getByText("Delete"));
  fireEvent.click(screen.getByText("Cancel"));
  expect(screen.queryByText("Confirm delete")).toBeNull();
  fireEvent.click(entry("Trial").getByText("Delete"));
  expect(sent("delete")).toEqual([]);
  fireEvent.click(entry("Trial").getByText("Confirm delete"));
  await waitFor(() =>
    expect(sent("delete")).toEqual([{ action: "delete", name: "trial" }]),
  );
  await waitFor(() => expect(screen.queryByText("Trial")).toBeNull());
  expect(screen.getByText("Baseline")).toBeTruthy();
  expect(window.confirm).not.toHaveBeenCalled();
});

it("saves and restores through the shared commands, blocking repeats", async () => {
  render(<SnapshotsPanel />);
  await screen.findAllByText("Restore");
  fireEvent.change(screen.getByLabelText("Snapshot name"), {
    target: { value: " hot " },
  });
  const save = screen.getByText<HTMLButtonElement>("Save");
  fireEvent.click(save);
  expect(useStudioStore.getState().pendingAction).toBe("Saving snapshot…");
  expect(save.disabled).toBe(true);
  fireEvent.submit(save.closest("form")!);
  await waitFor(() => expect(entry("Hot").getByText("Restore")).toBeTruthy());
  expect(sent("save")).toEqual([{ action: "save", name: "hot" }]);

  act(() => setStudio({ pendingAction: "Undoing…" }));
  const restore = entry("Trial").getByText<HTMLButtonElement>("Restore");
  expect(restore.disabled).toBe(true);
  act(() => setStudio({ pendingAction: null }));
  fireEvent.click(restore);
  await waitFor(() =>
    expect(useStudioStore.getState().notice?.text).toBe("Snapshot restored"),
  );
  expect(sent("restore")).toEqual([{ action: "restore", name: "trial" }]);
  expect(api.model).toHaveBeenCalledOnce();
});

it("compares from the chosen baseline to the snapshot", async () => {
  render(<SnapshotsPanel />);
  fireEvent.change(await screen.findByLabelText("Baseline"), {
    target: { value: "baseline" },
  });
  fireEvent.click(entry("Trial").getByText("Compare"));
  await screen.findByText("No changes");
  expect(sent("diff")).toEqual([
    { action: "diff", name: "baseline", compare_to: "trial", top_n: 10 },
  ]);
});
