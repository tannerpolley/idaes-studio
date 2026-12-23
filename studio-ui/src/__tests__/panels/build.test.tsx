import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import type { BuildPlan, PatchResult } from "../../api/contracts";
import { api } from "../../api/http";
import ChatDrawer from "../../panels/ChatDrawer";
import * as commands from "../../state/commands";
import {
  initialState,
  setStudio,
  useStudioStore,
} from "../../state/studioStore";

const preview: PatchResult = {
  ok: true,
  dry_run: true,
  dof_after: 0,
  rev: 4,
  state_seq: 2,
  struct_hash: "abc",
};
const plan: BuildPlan = {
  plan_id: "internal",
  planner: "builtin",
  request: "Cool the recycle",
  rev: 4,
  summary: "Cool the recycle stream",
  changes: [
    {
      kind: "add_equipment",
      description: "Install a cooler after the Recycle Compressor.",
    },
  ],
  assumptions: [
    {
      key: "heat_duty",
      label: "Cooler heat duty",
      units: "W",
      value: -5000,
      op_index: 0,
      note: "Start with modest cooling.",
    },
  ],
  ops: [{ op: "set_spec", target: "cooler_1.heat_duty", value: -5000 }],
  preview,
};
const model = {
  rev: 4,
  state_seq: 2,
  struct_hash: "abc",
  dof: 0,
  topology: { units: [{ name: "C101" }], arcs: { a07: {} } },
};
beforeEach(() => {
  setStudio({
    ...initialState,
    projection: model,
    rev: 4,
    unitSystem: "Metric",
  });
  vi.spyOn(api, "plan").mockResolvedValue({ plan });
  vi.spyOn(api, "build").mockResolvedValue({
    ...preview,
    rev: 5,
    dry_run: false,
  });
  vi.spyOn(api, "model").mockResolvedValue({ ...model, rev: 5 });
  vi.spyOn(api, "status").mockResolvedValue({
    rev: 5,
    state_seq: 2,
    undo_depth: 1,
    redo_depth: 0,
  });
  vi.spyOn(commands, "undo").mockResolvedValue({
    ...preview,
    rev: 6,
    dry_run: false,
  });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});
const button = (name: string) =>
  screen.getByRole("button", { name }) as HTMLButtonElement;
async function createPlan() {
  render(
    <div className="ai-drawer">
      <ChatDrawer />
    </div>,
  );
  fireEvent.click(button("Build with AI"));
  fireEvent.click(button("Add a cooler after the Recycle Compressor"));
  fireEvent.click(button("Create Plan"));
  await screen.findByText(plan.summary);
}
it("plans with display names and shows only the engineering review", async () => {
  await createPlan();
  expect(api.plan).toHaveBeenCalledWith({
    message: "Add a cooler after the Recycle Compressor",
    provider: "auto",
    names: { C101: "Recycle Compressor", a07: "Stream 7" },
  });
  screen.getByText("Install a cooler after the Recycle Compressor.");
  screen.getByText("Start with modest cooling.");
  screen.getByText("Degrees of Freedom after build: 0 (Ready)");
  expect(document.body.textContent).not.toMatch(
    /cooler_1|a07|heat_duty|set_spec|internal/,
  );
  fireEvent.click(button("Discard Plan"));
  expect(screen.queryByText(plan.summary)).toBeNull();
  expect(api.build).not.toHaveBeenCalled();
});
it("invalidates the preview immediately and checks only the latest edit in watts after 400 ms", async () => {
  const check = vi.spyOn(api, "previewPlan").mockResolvedValue({
    ...preview,
    ok: false,
    dof_after: 1,
    warnings: ["Check a07"],
  });
  await createPlan();
  vi.useFakeTimers();
  const input = screen.getByLabelText("Cooler heat duty");
  expect((input as HTMLInputElement).value).toBe("-5");
  fireEvent.change(input, { target: { value: "-7" } });
  expect(button("Build").disabled).toBe(true);
  await act(() => vi.advanceTimersByTimeAsync(200));
  fireEvent.change(input, { target: { value: "-7.5" } });
  await act(() => vi.advanceTimersByTimeAsync(399));
  expect(check).not.toHaveBeenCalled();
  await act(() => vi.advanceTimersByTimeAsync(1));
  expect(check).toHaveBeenCalledExactlyOnceWith({
    plan,
    values: { heat_duty: -7500 },
  });
  screen.getByText("Degrees of Freedom after build: 1 (Underspecified)");
  screen.getByText("Check Stream 7");
  expect(button("Build").disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("Cooler heat duty units"), {
    target: { value: "W" },
  });
  expect((input as HTMLInputElement).value).toBe("-7500");
});
it.each([
  ["Metric", "mol/s", "kmol/h", "80", 80 / 3.6],
  ["Field", "K", "°F", "1200", 273.15 + ((1200 - 32) * 5) / 9],
] as const)(
  "keeps each digit typed in %s units through preview and build",
  async (unitSystem, units, display, text, expected) => {
    setStudio({ unitSystem });
    const assumption = {
      key: "x",
      label: "Input",
      units,
      value: 10,
      op_index: 0,
    };
    const proposed: BuildPlan = {
      ...plan,
      assumptions: [assumption],
      ops: [{ op: "set_spec", target: "x", value: 10 }],
    };
    vi.mocked(api.plan).mockResolvedValue({ plan: proposed });
    vi.spyOn(api, "previewPlan").mockResolvedValue(preview);
    await createPlan();
    vi.useFakeTimers();
    const input = screen.getByLabelText("Input") as HTMLInputElement;
    const selector = screen.getByLabelText("Input units") as HTMLSelectElement;
    expect(selector.value).toBe(display);
    fireEvent.change(input, { target: { value: "" } });
    expect(button("Build").disabled).toBe(true);
    for (const digit of text) {
      fireEvent.change(input, { target: { value: input.value + digit } });
    }
    expect(input.value).toBe(text);
    await act(() => vi.advanceTimersByTimeAsync(400));
    const request = {
      plan: proposed,
      values: { x: expect.closeTo(expected, 9) },
    };
    expect(api.previewPlan).toHaveBeenCalledExactlyOnceWith(request);
    fireEvent.change(selector, { target: { value: units } });
    expect(input.valueAsNumber).toBeCloseTo(expected, 9);
    await act(async () => fireEvent.click(button("Build")));
    expect(api.build).toHaveBeenCalledExactlyOnceWith(request);
  },
);
it.each([true, false])(
  "applies once and guards undo when revision matches = %s",
  async (matches) => {
    await createPlan();
    fireEvent.click(button("Build"));
    await screen.findByText("Build applied");
    expect(api.build).toHaveBeenCalledExactlyOnceWith({
      plan,
      values: { heat_duty: -5000 },
    });
    expect(api.model).toHaveBeenCalledOnce();
    expect(api.status).toHaveBeenCalledOnce();
    expect(useStudioStore.getState().lastBuild).toEqual({
      rev: 5,
      summary: plan.summary,
    });
    if (!matches) act(() => setStudio({ rev: 6 }));
    fireEvent.click(button("Undo Build"));
    await screen.findByText(
      matches
        ? "Build undone"
        : "Other changes followed this build. Use Edit → Undo.",
    );
    expect(commands.undo).toHaveBeenCalledTimes(matches ? 1 : 0);
  },
);
it("blocks locked builds and asks for a fresh plan on a conflict", async () => {
  vi.mocked(api.build).mockRejectedValue(new Error("409 REV_CONFLICT"));
  await createPlan();
  act(() => setStudio({ staleWhileRunning: true }));
  expect(button("Build").disabled).toBe(true);
  act(() => setStudio({ staleWhileRunning: false }));
  fireEvent.click(button("Build"));
  await screen.findByText("The flowsheet changed. Create the plan again.");
  expect(button("Create Plan").disabled).toBe(false);
});
it("closes the assistant from the drawer header", () => {
  setStudio({ aiDrawerOpen: true });
  render(
    <div className="ai-drawer">
      <ChatDrawer />
    </div>,
  );
  fireEvent.click(button("Close AI Assistant"));
  expect(useStudioStore.getState().aiDrawerOpen).toBe(false);
});
