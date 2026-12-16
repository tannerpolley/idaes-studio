import { create } from "zustand";
import type {
  ModelProjection,
  WsEvent,
  DiagnosticsReport,
  IpoptIterationRow,
  JobProgress,
  SolveFinished,
  FlowsheetOp,
} from "../api/contracts";
import { api } from "../api/http";
export const rightTabs = [
  "Specs & Flip",
  "Streams",
  "Equations & Duals",
  "Diagnostics",
  "Optimize & Pareto",
] as const;
export const bottomTabs = ["Solver", "Activity", "Chat"] as const;
export const leftTabs = ["Palette", "Project Files", "Snapshots"] as const;
export interface StudioState {
  rev: number;
  stateSeq: number;
  lastEventSeq: number;
  needsResync: boolean;
  projection: ModelProjection | null;
  staleWhileRunning: boolean;
  diagnostics: DiagnosticsReport | null;
  activeJob: JobProgress | null;
  iterations: IpoptIterationRow[];
  solveStatus: SolveFinished["status"] | null;
  selectedUnitId: string | null;
  selectedArcId: string | null;
  activeRightTab: (typeof rightTabs)[number];
  activeBottomTab: (typeof bottomTabs)[number];
  leftRailTab: (typeof leftTabs)[number];
  leftRailOpen: boolean;
  bottomDrawerOpen: boolean;
  theme: "dark" | "light";
  paretoPreviewSnapshot: ModelProjection | null;
  mcpActivityFeed: WsEvent[];
  recentMcpEditUnitIds: string[];
  mcpClient: string | null;
  connectOpen: boolean;
  error: string | null;
  connected: boolean;
}
export const initialState: StudioState = {
  rev: 0,
  stateSeq: 0,
  lastEventSeq: 0,
  needsResync: false,
  projection: null,
  staleWhileRunning: false,
  diagnostics: null,
  activeJob: null,
  iterations: [],
  solveStatus: null,
  selectedUnitId: null,
  selectedArcId: null,
  activeRightTab: rightTabs[0],
  activeBottomTab: bottomTabs[0],
  leftRailTab: leftTabs[0],
  leftRailOpen: false,
  bottomDrawerOpen: true,
  theme: "dark",
  paretoPreviewSnapshot: null,
  mcpActivityFeed: [],
  recentMcpEditUnitIds: [],
  mcpClient: null,
  connectOpen: false,
  error: null,
  connected: false,
};
export function applyWsEvent(s: StudioState, e: WsEvent): StudioState {
  if (e.seq <= s.lastEventSeq && e.type !== "resync_required") return s;
  const next = {
    ...s,
    lastEventSeq: Math.max(s.lastEventSeq, e.seq),
    rev: Math.max(s.rev, e.rev),
    stateSeq: Math.max(s.stateSeq, e.state_seq),
    needsResync:
      s.needsResync ||
      e.type === "resync_required" ||
      (s.lastEventSeq > 0 && e.seq > s.lastEventSeq + 1),
  };
  if (e.actor.toLowerCase().startsWith("mcp:")) {
    next.mcpClient = e.actor.slice(4);
    next.mcpActivityFeed = [...s.mcpActivityFeed, e].slice(-200);
    if ("diff_summary" in e) {
      const diff = e.diff_summary;
      const ids =
        diff?.unit_ids ??
        diff?.changed_units ??
        diff?.units ??
        diff?.affected_units;
      next.recentMcpEditUnitIds = Array.isArray(ids)
        ? ids.filter((id): id is string => typeof id === "string")
        : [];
    }
  }
  if (e.rev < s.rev || e.state_seq < s.stateSeq) return next;
  switch (e.type) {
    case "topology_changed":
    case "workspace_reloaded":
      next.needsResync = true;
      next.diagnostics = null;
      next.solveStatus = null;
      break;
    case "model_state_updated":
      if (s.projection)
        next.projection = {
          ...s.projection,
          rev: e.rev,
          state_seq: e.state_seq,
          dof: e.dof,
        };
      next.needsResync = true;
      if (e.rev > s.rev) {
        next.solveStatus = null;
        next.diagnostics = null;
      }
      break;
    case "diagnostics_updated":
      next.diagnostics = e.report;
      break;
    case "solve_started":
      next.activeJob = { job_id: e.job_id, stage: "Starting" };
      next.staleWhileRunning = true;
      next.iterations = [];
      next.solveStatus = null;
      break;
    case "solve_stage_changed":
      next.activeJob = { job_id: e.job_id, stage: e.stage };
      break;
    case "solve_iteration":
      if (!s.activeJob || s.activeJob.job_id === e.job_id)
        next.iterations = [...s.iterations, ...e.iterations].slice(-2000);
      break;
    case "solve_finished":
      next.activeJob = null;
      next.staleWhileRunning = false;
      next.solveStatus = e.status;
      next.needsResync = true;
      next.error = e.error?.message ?? null;
      break;
  }
  return next;
}
export const useStudioStore = create<StudioState>(() => initialState);
export const setStudio = useStudioStore.setState;
export const visibleProjection = (s: StudioState) =>
  s.paretoPreviewSnapshot ?? s.projection;
export function previewSnapshot(model: ModelProjection | null) {
  setStudio({ paretoPreviewSnapshot: model && structuredClone(model) });
}
export function showError(error: unknown) {
  setStudio({ error: error instanceof Error ? error.message : String(error) });
}
export async function refreshModel() {
  const model = await api.model();
  setStudio((s) =>
    model.rev < s.rev || model.state_seq < s.stateSeq
      ? s
      : {
          projection: model,
          rev: model.rev,
          stateSeq: model.state_seq,
          staleWhileRunning: !!model.stale_while_running,
          diagnostics:
            model.diagnostics ?? (model.rev === s.rev ? s.diagnostics : null),
          needsResync: false,
        },
  );
}
export async function patch(...ops: [FlowsheetOp, ...FlowsheetOp[]]) {
  const s = useStudioStore.getState();
  if (s.paretoPreviewSnapshot || s.activeJob || s.staleWhileRunning)
    throw new Error("Model is read-only");
  const result = await api.patch({ expected_rev: s.rev, ops });
  if (!result.ok)
    throw new Error(result.errors?.[0]?.message ?? "Edit rejected");
  if (result.dof_after !== undefined) {
    setStudio((cur) =>
      cur.projection
        ? {
            rev: Math.max(cur.rev, result.rev),
            stateSeq: Math.max(cur.stateSeq, result.state_seq),
            projection: {
              ...cur.projection,
              rev: Math.max(cur.projection.rev, result.rev),
              state_seq: Math.max(cur.projection.state_seq, result.state_seq),
              dof: result.dof_after!,
            },
          }
        : {},
    );
  }
  await refreshModel();
  return result;
}
