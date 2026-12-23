import { api, sessionToken } from "../api/http";
import {
  applyPatchWarnings,
  patch,
  refreshModel,
  refreshStatus,
  scheduleStatus,
  setStudio,
  setTheme,
  useStudioStore,
  type StudioState,
  type UnitSystem,
} from "./studioStore";
export { refreshStatus } from "./studioStore";

async function withPending<T>(
  label: string,
  work: () => Promise<T>,
): Promise<T | undefined> {
  if (useStudioStore.getState().pendingAction) return undefined;
  setStudio({ pendingAction: label });
  try {
    return await work();
  } finally {
    setStudio({ pendingAction: null });
  }
}

export async function cancel() {
  const { activeJob } = useStudioStore.getState();
  if (activeJob) return api.cancel(activeJob.job_id);
}
export function solve() {
  const { activeJob, projection } = useStudioStore.getState();
  if (activeJob) return cancel();
  return startJob(
    () => api.solve({ wait: false, mode: projection?.mode, pipeline: "auto" }),
    "solve",
  );
}
export function solveFromCurrentPoint() {
  return startJob(
    () => api.solve({ wait: false, pipeline: "direct" }),
    "solve",
  );
}
export function continuationSolve(opts: {
  variable: string;
  target: number;
  stepInit?: number;
}) {
  return startJob(
    () =>
      api.solve({
        wait: false,
        pipeline: "homotopy",
        homotopy: {
          variables: [opts.variable],
          targets: [opts.target],
          ...(opts.stepInit != null ? { step_init: opts.stepInit } : {}),
        },
      }),
    "solve",
  );
}
export function initialize(opts?: {
  strategy?: StudioState["initMethod"];
  targets?: string[];
}) {
  return startJob(
    () =>
      api.initialize({
        wait: false,
        ...(opts?.strategy ? { strategy: opts.strategy } : {}),
        ...(opts?.targets?.length ? { targets: opts.targets } : {}),
      }),
    "initialize",
  );
}
async function startJob(
  run: typeof api.initialize,
  kind: "solve" | "initialize",
) {
  const openDrawer =
    typeof window !== "undefined" ? window.innerHeight >= 900 : true;
  setStudio({
    ...(openDrawer
      ? { bottomDrawerOpen: true, activeBottomTab: "Solver" }
      : {}),
    activeJobKind: kind,
    solveStartedAt: new Date().toISOString(),
  });
  const seq = useStudioStore.getState().lastEventSeq;
  try {
    const job = await run();
    if (job.error) throw Error(job.error.message);
    if (job.status === "queued" || job.status === "running") {
      setStudio((s) =>
        s.lastEventSeq === seq
          ? {
              activeJob: { stage: job.status, job_id: job.job_id },
              iterations: [],
              staleWhileRunning: true,
            }
          : s,
      );
    } else {
      setStudio({ activeJobKind: null, solveStartedAt: null });
      await refreshModel();
    }
  } catch (err) {
    setStudio({ activeJobKind: null, solveStartedAt: null });
    throw err;
  }
}
export function setMode(mode: "simulate" | "optimize") {
  return patch({ op: "set_mode", mode });
}
async function historyEdit(action: "undo" | "redo") {
  return withPending(action === "undo" ? "Undoing…" : "Redoing…", async () => {
    const result = await api[action]();
    if (!result.ok) throw Error(result.errors?.[0]?.message ?? "Edit failed");
    applyPatchWarnings(result.warnings);
    scheduleStatus();
    await refreshModel();
    return result;
  });
}
export const undo = () => historyEdit("undo");
export const redo = () => historyEdit("redo");

export function toggleTheme() {
  const next = useStudioStore.getState().theme === "dark" ? "light" : "dark";
  setTheme(next);
  return next;
}

export async function saveSnapshot(name?: string) {
  return withPending("Saving snapshot…", async () => {
    const trimmed = name?.trim();
    const result = await api.snapshots({
      action: "save",
      ...(trimmed ? { name: trimmed } : {}),
    });
    setStudio({
      notice: {
        text: trimmed ? `Saved snapshot ${trimmed}` : "Snapshot saved",
      },
    });
    return result;
  });
}

export async function restoreSnapshot(name: string) {
  return withPending("Restoring snapshot…", async () => {
    const result = await api.snapshots({ action: "restore", name });
    setStudio({ announcedLimitWarnings: [] });
    await Promise.all([refreshModel(), refreshStatus(), refreshManifest()]);
    setStudio((s) => ({
      ...(s.notice?.source === "limit_warnings"
        ? {}
        : { notice: { text: "Snapshot restored" } }),
      restoredSnapshot: { name, rev: s.rev, stateSeq: s.stateSeq },
    }));
    return result;
  });
}

export async function reloadWorkspace() {
  return withPending("Reloading workspace…", async () => {
    const response = await fetch("/api/reload", {
      method: "POST",
      headers: {
        Authorization: "Bearer " + sessionToken(),
        "Content-Type": "application/json",
      },
      body: "{}",
    });
    if (!response.ok) {
      throw new Error(response.status + " " + (await response.text()));
    }
    setStudio({ announcedLimitWarnings: [] });
    await Promise.all([refreshModel(), refreshStatus(), refreshManifest()]);
    setStudio((s) => ({
      ...(s.notice?.source === "limit_warnings"
        ? {}
        : { notice: { text: "Workspace reloaded" } }),
      restoredSnapshot: null,
    }));
  });
}

let retry = false;
let requestId = 0;
export async function refreshManifest() {
  const id = ++requestId;
  retry = false;
  try {
    const manifest = await api.manifest();
    if (id === requestId) setStudio({ manifest });
  } catch (error) {
    if (id !== requestId) return;
    if (!(error instanceof Error && /^409\b/.test(error.message))) throw error;
    retry = true;
  }
}
export async function retryManifest() {
  if (retry) await refreshManifest();
}
export async function runDiagnostics(extra: string[] = []) {
  openResults("Diagnostics");
  const checks = [...new Set(["structural", "numerical", ...extra])];
  const r = await api.diagnostics({ checks });
  setStudio((s) =>
    r.rev === s.rev && r.state_seq === s.stateSeq
      ? { diagnostics: r.report }
      : s,
  );
}
let nonce = 0;
export function requestCanvas(
  kind: NonNullable<StudioState["canvasCommand"]>["kind"],
) {
  setStudio({
    canvasCommand: { kind, nonce: ++nonce },
    activeCenterTab: "Flowsheet",
  });
}
export function setUnitSystem(unitSystem: UnitSystem) {
  localStorage.setItem("studio.unitSystem", unitSystem);
  setStudio({ unitSystem, displayUnits: {} });
}
export function openResults(
  activeResultSection: StudioState["activeResultSection"],
) {
  setStudio({ activeCenterTab: "Results & Reports", activeResultSection });
}
export function showVariable(name: string) {
  setStudio({
    activeCenterTab: "Results & Reports",
    activeResultSection: "Variables",
    variableFocus: name,
    equationFocus: null,
  });
}
export function showEquation(name: string) {
  setStudio({
    activeCenterTab: "Results & Reports",
    activeResultSection: "Equations",
    equationFocus: name,
    variableFocus: null,
  });
}
