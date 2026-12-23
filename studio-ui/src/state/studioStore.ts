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
import { message } from "../utils/engineeringFormat";
import { parseError } from "../utils/errors";
import { fixedLimitWarnings } from "../utils/limitWarnings";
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

export type NoticeAction =
  | "diagnostics"
  | "thermodynamics"
  | "files"
  | "reload";

export type Notice = {
  text: string;
  action?: NoticeAction;
  source?: "limit_warnings";
};

export type SpecDraft = {
  fixed?: boolean;
  value?: string;
  lb?: string;
  ub?: string;
};

export type LastSolve = {
  kind: "solve" | "initialize";
  status: SolveFinished["status"];
  rev: number;
  termination: string | null;
  iterations: number | null;
  /** IPOPT's last printed value, not an independent residual check. */
  primalInfeasibility: number | null;
  /** The final iterate was saved, then the values from before the run restored. */
  iterateRecovered: boolean;
  seconds: number | null;
  message: string | null;
};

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
  activeCenterTab: (typeof centerTabs)[number] | "economics";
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
  activeJobKind: "solve" | "initialize" | null;
  iterations: IpoptIterationRow[];
  solveStatus: SolveFinished["status"] | null;
  solveStartedAt: string | null;
  /** The job that `iterations` and `solveStartedAt` belong to. */
  runJobId: string | null;
  /** Sequence of the latest start or finish; an older finish is superseded. */
  outcomeSeq: number;
  lastSolve: LastSolve | null;
  resultsRev: number | null;
  /** The snapshot this page restored last. Its values are not a solve. */
  restoredSnapshot: { name: string; rev: number; stateSeq: number } | null;
  specDrafts: Record<string, SpecDraft>;
  displayUnits: Record<string, string>;
  activePackage: string | null;
  inspectorOpen: boolean;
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
  errorAction: NoticeAction | null;
  notice: Notice | null;
  announcedLimitWarnings: string[];
  pendingAction: string | null;
  projectName: string | null;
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
  activeJobKind: null,
  iterations: [],
  solveStatus: null,
  solveStartedAt: null,
  runJobId: null,
  outcomeSeq: 0,
  lastSolve: null,
  resultsRev: null,
  restoredSnapshot: null,
  specDrafts: {},
  displayUnits: {},
  activePackage: null,
  inspectorOpen: true,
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
  errorAction: null,
  notice: null,
  announcedLimitWarnings: [],
  pendingAction: null,
  projectName: null,
  connected: false,
};

export const isStale = (s: StudioState) =>
  s.resultsRev != null && s.rev > s.resultsRev;

export const isLocked = (s: StudioState) =>
  !!(
    s.activeJob ||
    s.staleWhileRunning ||
    s.paretoPreviewSnapshot ||
    s.pendingAction ||
    !s.projection
  );

export function isEmptyFlowsheet(
  m: ModelProjection | null | undefined,
): boolean {
  const units = m?.topology?.units;
  if (units == null) return false;
  if (Array.isArray(units)) return units.length === 0;
  if (typeof units === "object") return Object.keys(units).length === 0;
  return false;
}

/** A nonempty model whose values no solve has verified. */
export const isUnverified = (s: StudioState) =>
  s.projection != null &&
  !isEmptyFlowsheet(s.projection) &&
  !s.paretoPreviewSnapshot &&
  s.resultsRev == null &&
  s.solveStatus !== "converged";

/** The restored snapshot, while its values are still the ones on screen. */
export const activeRestoredSnapshot = (s: StudioState) =>
  s.restoredSnapshot != null &&
  s.resultsRev == null &&
  !s.lastSolve &&
  s.rev === s.restoredSnapshot.rev &&
  s.stateSeq === s.restoredSnapshot.stateSeq
    ? s.restoredSnapshot
    : null;

/** An optimization is meant to have free variables; a simulation is not. */
export const isFullySpecified = ({ projection }: StudioState) =>
  projection?.dof === 0 ||
  (projection?.mode === "optimize" && projection.dof > 0);

/** A short label for calculated values that are not the current solution. */
export function valuesLabel(s: StudioState) {
  if (s.paretoPreviewSnapshot) return null;
  if (isStale(s)) return "Out of date";
  if (!isUnverified(s)) return null;
  return activeRestoredSnapshot(s) ? "Snapshot (unverified)" : "Not solved";
}

/** Record an outcome once, from the live event or the copy kept in the status. */
function applyFinish(s: StudioState, e: SolveFinished): StudioState {
  if (e.seq <= s.outcomeSeq) return s;
  const next = {
    ...s,
    outcomeSeq: e.seq,
    solveStatus: e.status,
    solveStartedAt: null,
    activeJobKind: null,
    restoredSnapshot: null,
  };
  if (e.job_id.startsWith("example:")) {
    // Recorded results of a loaded example, not a run.
    next.lastSolve = null;
    next.iterations = [];
    next.resultsRev = e.rev;
    next.error = next.errorAction = null;
    return next;
  }
  const sameJob = s.runJobId === e.job_id;
  if (!sameJob) next.iterations = [];
  const seconds =
    sameJob && s.solveStartedAt
      ? (Date.parse(e.timestamp) - Date.parse(s.solveStartedAt)) / 1000
      : NaN;
  const parsedError = e.error ? parseError(e.error) : null;
  next.lastSolve = {
    kind: e.kind ?? s.activeJobKind ?? "solve",
    status: e.status,
    rev: e.rev,
    termination: e.termination_condition ?? null,
    iterations: e.iterations ?? null,
    primalInfeasibility: e.primal_infeasibility ?? null,
    iterateRecovered: e.iterate_recovered ?? false,
    seconds: seconds >= 0 ? seconds : null,
    message: parsedError?.text ?? null,
  };

  if (e.status === "converged") {
    next.resultsRev = e.rev;
    next.error = null;
    next.errorAction = null;
  } else if (e.status === "failed" || e.status === "infeasible") {
    next.resultsRev = null;
    next.error = parsedError?.text ?? null;
    next.errorAction = "diagnostics";
  } else {
    // cancelled or timeout: kernel restores previous values. Null means they are
    // not known to be solved; an older server leaves the field out.
    if (e.results_rev !== undefined) next.resultsRev = e.results_rev;
    next.error = parsedError?.text ?? null;
    next.errorAction = null;
    next.notice = {
      text:
        e.status === "timeout"
          ? "Solver timed out; previous values were restored"
          : "Run stopped; previous values were restored",
    };
  }
  return next;
}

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
      next.runJobId = e.job_id;
      next.outcomeSeq = e.seq;
      next.solveStartedAt = e.timestamp || s.solveStartedAt || new Date().toISOString();
      break;
    case "solve_stage_changed":
      next.activeJob = { job_id: e.job_id, stage: e.stage };
      break;
    case "solve_iteration":
      if (!s.activeJob || s.activeJob.job_id === e.job_id) {
        const sameJob = s.runJobId === e.job_id;
        if (!sameJob) {
          next.runJobId = e.job_id;
          next.solveStartedAt = null;
        }
        next.iterations = [
          ...(sameJob ? s.iterations : []),
          ...e.iterations,
        ].slice(-2000);
      }
      break;
    case "solve_finished": {
      next.activeJob = null;
      next.staleWhileRunning = false;
      next.needsResync = true;
      return applyFinish(next, e);
    }
  }
  return next;
}
export const useStudioStore = create<StudioState>(() => initialState);
type Update =
  | Partial<StudioState>
  | ((state: StudioState) => Partial<StudioState>);
export function setStudio(update: StudioState, replace: true): void;
export function setStudio(update: Update): void;
export function setStudio(update: Update, replace = false) {
  useStudioStore.setState((state) => {
    const change = typeof update === "function" ? update(state) : update;
    if (change === state) return state;
    const next = { ...(replace ? initialState : state), ...change };
    if (
      !replace &&
      "error" in change &&
      change.error !== state.error &&
      !("errorAction" in change)
    ) {
      next.errorAction = null;
    }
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
  const parsed = parseError(error);
  setStudio({
    error: parsed.text,
    errorAction: parsed.action ?? null,
  });
  if (parsed.code === "REV_CONFLICT") {
    void refreshModel().catch(() => {});
  }
}
export function setSpecDraft(name: string, draft: SpecDraft) {
  setStudio((s) => ({
    specDrafts: { ...s.specDrafts, [name]: draft },
  }));
}
export function clearSpecDraft(name: string) {
  setStudio((s) => {
    if (!Object.hasOwn(s.specDrafts, name)) return s;
    const next = { ...s.specDrafts };
    delete next[name];
    return { specDrafts: next };
  });
}
export function clearSpecDrafts() {
  setStudio({ specDrafts: {} });
}
export function setDisplayUnit(name: string, unit: string) {
  setStudio((s) => ({
    displayUnits: { ...s.displayUnits, [name]: unit },
  }));
}
export function setActivePackage(activePackage: string | null) {
  setStudio({ activePackage });
}
export function setNotice(notice: Notice | null) {
  setStudio({ notice });
}
export function clearNotice() {
  setStudio({ notice: null });
}
export function setInspectorOpen(inspectorOpen: boolean) {
  try {
    localStorage.setItem("studio.inspectorOpen", String(inspectorOpen));
  } catch {
    // Ignore storage failures.
  }
  setStudio({ inspectorOpen });
}
export function setTheme(theme: "light" | "dark") {
  try {
    localStorage.setItem("studio.theme", theme);
  } catch {
    // Ignore storage failures.
  }
  setStudio({ theme });
}
function canonicalLimitWarnings(messages: readonly string[]): string[] {
  return Array.from(new Set(messages.map((w) => message(w)))).sort();
}

function sameStringArray(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((v, i) => v === b[i]);
}

export async function refreshModel() {
  const model = await api.model();
  setStudio((s) => {
    if (model.rev < s.rev || model.state_seq < s.stateSeq) return s;
    let specDrafts = s.specDrafts;
    if (Array.isArray(model.variables) && Object.keys(s.specDrafts).length > 0) {
      const names = new Set(model.variables.map((v) => v.name));
      const kept = Object.entries(s.specDrafts).filter(([k]) => names.has(k));
      if (kept.length !== Object.keys(s.specDrafts).length) {
        specDrafts = Object.fromEntries(kept);
      }
    }
    let notice = s.notice;
    let announcedLimitWarnings = s.announcedLimitWarnings;
    if (model.diagnostics != null) {
      const limitWarnings = fixedLimitWarnings(model.diagnostics);
      if (limitWarnings.length > 0) {
        const canonical = canonicalLimitWarnings(
          limitWarnings.map((w) => w.message),
        );
        if (!sameStringArray(canonical, s.announcedLimitWarnings)) {
          notice = {
            text: limitWarnings.map((w) => message(w.message)).join(" · "),
            action: "diagnostics",
            source: "limit_warnings",
          };
          announcedLimitWarnings = canonical;
        }
      } else {
        announcedLimitWarnings = [];
        if (s.notice?.source === "limit_warnings") {
          notice = null;
        }
      }
    }
    return {
      projection: model,
      rev: model.rev,
      stateSeq: model.state_seq,
      staleWhileRunning: !!model.stale_while_running,
      diagnostics:
        model.diagnostics ?? (model.rev === s.rev ? s.diagnostics : null),
      needsResync: false,
      specDrafts,
      notice,
      announcedLimitWarnings,
    };
  });
}
export function applyPatchWarnings(rawWarnings?: string[]) {
  const warnings = (rawWarnings ?? []).filter(
    (w) => !/degrees?\s+of\s+freedom/i.test(w),
  );
  const limitMsgs: string[] = [];
  const otherMsgs: string[] = [];
  for (const w of warnings) {
    if (/ limit of /i.test(w)) limitMsgs.push(w);
    else otherMsgs.push(w);
  }
  if (otherMsgs.length > 0) {
    setStudio({
      notice: { text: warnings.map((w) => message(w)).join(" · ") },
    });
  } else if (limitMsgs.length > 0) {
    const canonical = canonicalLimitWarnings(limitMsgs);
    setStudio((cur) => {
      if (canonical.every((w) => cur.announcedLimitWarnings.includes(w))) {
        return cur;
      }
      return {
        notice: {
          text: limitMsgs.map((w) => message(w)).join(" · "),
          action: "diagnostics",
          source: "limit_warnings",
        },
        announcedLimitWarnings: canonical,
      };
    });
  } else {
    setStudio((cur) =>
      cur.notice?.source === "limit_warnings" &&
      fixedLimitWarnings(cur.diagnostics ?? cur.projection?.diagnostics)
        .length === 0
        ? { notice: null, announcedLimitWarnings: [] }
        : cur,
    );
  }
}
export async function patch(...ops: [FlowsheetOp, ...FlowsheetOp[]]) {
  const s = useStudioStore.getState();
  if (s.paretoPreviewSnapshot || s.activeJob || s.staleWhileRunning)
    throw new Error("Model is read-only");
  const result = await api.patch({ expected_rev: s.rev, ops });
  if (!result.ok)
    throw new Error(result.errors?.[0]?.message ?? "Edit rejected");
  applyPatchWarnings(result.warnings);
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
  setStudio((s) => {
    if (status.rev < s.rev || status.state_seq < s.stateSeq) return s;
    const next = {
      ...s,
      undoDepth: status.undo_depth,
      redoDepth: status.redo_depth,
      projectName:
        status.project === undefined ? s.projectName : status.project,
      activeJob:
        status.active_job === undefined ? s.activeJob : status.active_job,
      mcpClient:
        status.mcp_clients === undefined
          ? s.mcpClient
          : (status.mcp_clients[0] ?? null),
    };
    const finish = status.last_finished;
    // Restored snapshots change values at the same revision, so the server drops
    // the outcome. `seq` guards against a status read before a newer finish.
    if (
      finish === null &&
      !next.activeJob &&
      s.outcomeSeq > 0 &&
      (status.seq ?? 0) > s.outcomeSeq
    )
      return {
        ...next,
        lastSolve: null,
        solveStatus: null,
        resultsRev: null,
        iterations: [],
        ...(s.errorAction === "diagnostics"
          ? { error: null, errorAction: null }
          : {}),
      };
    if (!finish || next.activeJob || finish.seq <= s.outcomeSeq) return next;
    const applied = applyFinish(next, finish);
    // The model was edited since, so only the out-of-date outcome is news.
    return finish.rev < status.rev
      ? {
          ...applied,
          solveStatus: null,
          error: s.error,
          errorAction: s.errorAction,
          notice: s.notice,
        }
      : applied;
  });
}
