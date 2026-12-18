import { api } from "../api/http";
import {
  patch,
  refreshModel,
  scheduleStatus,
  setStudio,
  useStudioStore,
  type StudioState,
  type UnitSystem,
} from "./studioStore";
export { refreshStatus } from "./studioStore";

export async function cancel() {
  const { activeJob } = useStudioStore.getState();
  if (activeJob) return api.cancel(activeJob.job_id);
}
export function solve() {
  const { activeJob, projection } = useStudioStore.getState();
  if (activeJob) return cancel();
  return startJob(() =>
    api.solve({ wait: false, mode: projection?.mode, pipeline: "auto" }),
  );
}
export function solveFromCurrentPoint() {
  return startJob(() => api.solve({ wait: false, pipeline: "direct" }));
}
export function continuationSolve(opts: {
  variable: string;
  target: number;
  stepInit?: number;
}) {
  return startJob(() =>
    api.solve({
      wait: false,
      pipeline: "homotopy",
      homotopy: {
        variables: [opts.variable],
        targets: [opts.target],
        ...(opts.stepInit != null ? { step_init: opts.stepInit } : {}),
      },
    }),
  );
}
export function initialize(opts?: {
  strategy?: StudioState["initMethod"];
  targets?: string[];
}) {
  return startJob(() =>
    api.initialize({
      wait: false,
      ...(opts?.strategy ? { strategy: opts.strategy } : {}),
      ...(opts?.targets?.length ? { targets: opts.targets } : {}),
    }),
  );
}
async function startJob(run: typeof api.initialize) {
  setStudio({ bottomDrawerOpen: true, activeBottomTab: "Solver" });
  const seq = useStudioStore.getState().lastEventSeq;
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
  } else await refreshModel();
}
export function setMode(mode: "simulate" | "optimize") {
  return patch({ op: "set_mode", mode });
}
async function historyEdit(action: "undo" | "redo") {
  const result = await api[action]();
  if (!result.ok) throw Error(result.errors?.[0]?.message ?? "Edit failed");
  scheduleStatus();
  await refreshModel();
  return result;
}
export const undo = () => historyEdit("undo");
export const redo = () => historyEdit("redo");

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
  setStudio({ unitSystem });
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
