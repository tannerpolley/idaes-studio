import type { DynamicsView } from "../panels/dynamics/model";
import { create } from "zustand";
import type {
  InitializeFlowsheetInput,
  ModelProjection,
  StudioManifest,
  WsEvent,
  DiagnosticsReport,
  IpoptIterationRow,
  JobProgress,
  SolveFinished,
  FlowsheetOp,
} from "../api/contracts";
import { api } from "../api/http";
export const menus = [
  "File",
  "Edit",
  "Insert",
  "Solve",
  "Tools",
  "View",
  "Help",
] as const;
export const ribbonTabs = [
  "Flowsheet",
  "Setup",
  "Initialization",
  "Simulation",
  "Optimization",
  "Results",
  "AI Assistant",
] as const;
export const centerTabs = [
  "Flowsheet",
  "Compounds & Thermodynamics",
  "Stream Table",
  "Results & Reports",
  "Examples",
  "Dynamics",
] as const;
export const resultSections = [
  "Convergence",
  "Diagnostics",
  "Equations",
  "Variables",
  "Optimization",
  "Summary Report",
] as const;
export const rightTabs = [
  "General",
  "Connections",
  "Calculation Parameters",
  "Inlet / Outlet Streams",
  "Thermal & Results",
] as const;
export const bottomTabs = ["Solver", "Activity"] as const;
export const leftTabs = ["Palette", "Project Files", "Snapshots"] as const;
export type UnitSystem = "SI" | "Metric" | "Field";

export type MultiSelection = {
  units: string[];
  arcs: string[];
  energy: string[];
};

const savedSystem = localStorage.getItem("studio.unitSystem");
export interface StudioState {
  dynamics: DynamicsView;
  openMenu: (typeof menus)[number] | null;
  activeRibbonTab: (typeof ribbonTabs)[number];
  ribbonCollapsed: boolean;
  activeCenterTab: (typeof centerTabs)[number]
    | "economics";
  activeResultSection: (typeof resultSections)[number];
  unitSystem: UnitSystem;
  aiDrawerOpen: boolean;
  aiMode: "build" | "ask";
  manifest: StudioManifest | null;
  undoDepth: number;
  redoDepth: number;
  multiSelection: MultiSelection | null;
  equationFocus: string | null;
  variableFocus: string | null;
  initMethod: NonNullable<InitializeFlowsheetInput["strategy"]>;
  initScope: "flowsheet" | "selected";
  selectedEnergyId: string | null;
  showEnergyStreams: boolean;
  canvasCommand: { kind: "fit" | "layout" | "delete"; nonce: number } | null;
  lastBuild: { rev: number; summary: string } | null;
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
  dynamics: {},
  openMenu: null,
  activeRibbonTab: "Flowsheet",
  ribbonCollapsed: false,
  activeCenterTab: "Flowsheet",
  activeResultSection: "Diagnostics",
  unitSystem:
    savedSystem === "Field" || savedSystem === "SI" ? savedSystem : "Metric",
  aiDrawerOpen: false,
  aiMode: "ask",
  manifest: null,
  undoDepth: 0,
  redoDepth: 0,
  multiSelection: null,
  equationFocus: null,
  variableFocus: null,
  initMethod: "auto",
  initScope: "flowsheet",
  selectedEnergyId: null,
  showEnergyStreams: true,
  canvasCommand: null,
  lastBuild: null,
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
  activeRightTab: "Calculation Parameters",
  activeBottomTab: bottomTabs[0],
  leftRailTab: leftTabs[0],
  leftRailOpen: false,
  bottomDrawerOpen: false,
  theme: "light",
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
  }
  if (/^(mcp|chat):/i.test(e.actor) && "diff_summary" in e) {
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
type Update =
  Partial<StudioState> | ((state: StudioState) => Partial<StudioState>);
export function setStudio(update: StudioState, replace: true): void;
export function setStudio(update: Update): void;
export function setStudio(update: Update, replace = false) {
  useStudioStore.setState((state) => {
    const change = typeof update === "function" ? update(state) : update;
    if (change === state) return state;
    const next = { ...(replace ? initialState : state), ...change };
    if (
      change.multiSelection != null &&
      change.multiSelection !== state.multiSelection
    ) {
      next.selectedUnitId = next.selectedArcId = next.selectedEnergyId = null;
      return next;
    }
    if (
      change.selectedUnitId != null ||
      change.selectedArcId != null ||
      change.selectedEnergyId != null
    )
      next.multiSelection = null;
    if (
      change.selectedEnergyId != null &&
      change.selectedEnergyId !== state.selectedEnergyId
    )
      next.selectedUnitId = next.selectedArcId = null;
    else if (
      change.selectedArcId != null &&
      change.selectedArcId !== state.selectedArcId
    )
      next.selectedUnitId = next.selectedEnergyId = null;
    else if (change.selectedUnitId != null)
      next.selectedArcId = next.selectedEnergyId = null;
    return next;
  }, true);
}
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
  scheduleStatus();
  await refreshModel();
  return result;
}

let statusTimer: number;
export function scheduleStatus() {
  clearTimeout(statusTimer);
  statusTimer = window.setTimeout(
    () => void refreshStatus().catch(showError),
    150,
  );
}
export async function refreshStatus() {
  const status = await api.status();
  setStudio((s) =>
    status.rev < s.rev || status.state_seq < s.stateSeq
      ? s
      : {
          undoDepth: status.undo_depth,
          redoDepth: status.redo_depth,
          activeJob:
            status.active_job === undefined ? s.activeJob : status.active_job,
          mcpClient:
            status.mcp_clients === undefined
              ? s.mcpClient
              : (status.mcp_clients[0] ?? null),
        },
  );
}
