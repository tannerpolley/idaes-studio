import { api } from "../../api/http";
import { refreshManifest, retryManifest } from "../../state/commands";
import { afterEach, expect, it, vi } from "vitest";
import {
  applyWsEvent,
  scheduleStatus,
  initialState,
  setStudio,
  useStudioStore,
} from "../../state/studioStore";
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  setStudio(initialState, true);
});
it("highlights assistant edits without changing the connected client", () => {
  const next = applyWsEvent(
    { ...initialState, mcpClient: "external" },
    {
      type: "model_state_updated",
      actor: "chat:planner",
      rev: 1,
      state_seq: 1,
      seq: 1,
      dof: 0,
      timestamp: "2026-01-01T00:00:00Z",
      diff_summary: { unit_ids: ["R101"] },
    },
  );
  expect(next.recentMcpEditUnitIds).toEqual(["R101"]);
  expect(next.mcpClient).toBe("external");
  expect(next.mcpActivityFeed).toHaveLength(0);
});
it("selects only one unit, material stream or energy stream", () => {
  setStudio({ selectedUnitId: "M101" });
  setStudio({ selectedArcId: "a01" });
  expect(useStudioStore.getState()).toMatchObject({
    selectedUnitId: null,
    selectedArcId: "a01",
    selectedEnergyId: null,
  });
  setStudio(() => ({ selectedEnergyId: "heat" }));
  expect(useStudioStore.getState()).toMatchObject({
    selectedUnitId: null,
    selectedArcId: null,
    selectedEnergyId: "heat",
  });
  setStudio((s) => ({ ...s, selectedUnitId: "R101" }));
  expect(useStudioStore.getState()).toMatchObject({
    selectedUnitId: "R101",
    selectedArcId: null,
    selectedEnergyId: null,
  });
});

it("retries a busy manifest once the solver finishes", async () => {
  const manifest = { rev: 1, struct_hash: "abc" };
  const load = vi
    .spyOn(api, "manifest")
    .mockRejectedValueOnce(Error("409 Busy"))
    .mockResolvedValueOnce(manifest);
  await refreshManifest();
  expect(useStudioStore.getState().manifest).toBeNull();
  await retryManifest();
  expect(useStudioStore.getState().manifest).toEqual(manifest);
  await retryManifest();
  expect(load).toHaveBeenCalledTimes(2);
});
it("combines consecutive history updates into one status request", async () => {
  vi.useFakeTimers();
  const status = vi
    .spyOn(api, "status")
    .mockResolvedValue({ rev: 1, state_seq: 1, undo_depth: 3, redo_depth: 2 });
  scheduleStatus();
  await vi.advanceTimersByTimeAsync(100);
  scheduleStatus();
  await vi.advanceTimersByTimeAsync(149);
  expect(status).not.toHaveBeenCalled();
  await vi.advanceTimersByTimeAsync(1);
  expect(status).toHaveBeenCalledTimes(1);
  expect(useStudioStore.getState()).toMatchObject({
    undoDepth: 3,
    redoDepth: 2,
  });
});
