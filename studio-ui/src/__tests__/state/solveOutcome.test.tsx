import { act, cleanup, render } from "@testing-library/react";
import type { ComponentType } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { SolveFinished, WsEvent } from "../../api/contracts";
import { api, type Status } from "../../api/http";
import SolverChart from "../../panels/SolverChart";
import StreamTable from "../../panels/workspace/StreamTable";
import SummaryReport from "../../panels/workspace/SummaryReport";
import { StatusStrip } from "../../shell/StatusStrip";
import {
  applyWsEvent,
  initialState,
  isStale,
  refreshStatus,
  setStudio,
  useStudioStore,
} from "../../state/studioStore";

const at = (seconds: number) =>
  new Date(Date.UTC(2026, 0, 1, 0, 0, seconds)).toISOString();
const base = { rev: 3, state_seq: 3, actor: "human" };
const finish = (change: Partial<SolveFinished> = {}): SolveFinished => ({
  ...base,
  type: "solve_finished",
  seq: 10,
  job_id: "a",
  timestamp: at(9),
  status: "converged",
  kind: "solve",
  termination_condition: "convergenceCriteriaSatisfied",
  iterations: 5,
  primal_infeasibility: 5.8e-13,
  ...change,
});
const start = (job_id: string, seq: number): WsEvent => ({
  ...base,
  type: "solve_started",
  seq,
  job_id,
  mode: "simulate",
  timestamp: at(seq),
});
const rows = (job_id: string, seq: number): WsEvent => ({
  ...base,
  type: "solve_iteration",
  seq,
  job_id,
  timestamp: at(seq),
  iterations: [{ iter: 42, obj: 0, inf_pr: 0.5, inf_du: 0.5 }],
});
const state = () => useStudioStore.getState();
const send = (...events: WsEvent[]) =>
  act(() => events.forEach((e) => setStudio((s) => applyWsEvent(s, e))));
const serve = (change: Partial<Status>) =>
  vi.spyOn(api, "status").mockResolvedValue({
    rev: 3,
    state_seq: 3,
    undo_depth: 0,
    redo_depth: 0,
    active_job: null,
    ...change,
  });

afterEach(() => {
  cleanup();
  setStudio(initialState, true);
  vi.restoreAllMocks();
});

it("reports the finished run even when no iteration rows arrived", () => {
  send(start("a", 1), finish());
  expect(state().lastSolve).toMatchObject({
    iterations: 5,
    primalInfeasibility: 5.8e-13,
    seconds: 8,
  });
});

it("does not present rows or timing of another job as this one's", () => {
  // The start of job b was missed.
  send(start("a", 1), rows("a", 2), finish({ job_id: "b" }));
  expect(state().iterations).toEqual([]);
  expect(state().lastSolve).toMatchObject({ iterations: 5, seconds: null });
  send(rows("c", 11));
  expect(state().iterations).toHaveLength(1);
});

it("leaves the numbers out for an event without the newer fields", () => {
  const { seq, job_id, status, timestamp } = finish();
  send(start("a", 1), rows("a", 2), {
    ...base,
    type: "solve_finished",
    seq,
    job_id,
    status,
    timestamp,
  });
  expect(state().lastSolve).toMatchObject({
    kind: "solve",
    termination: null,
    iterations: null,
    primalInfeasibility: null,
  });
  render(<StatusStrip />);
  expect(document.body.textContent).toBe("Converged · 8.0 s");
});

it("reads another client's initialization as an initialization", () => {
  send(finish({ kind: "initialize", iterations: null, primal_infeasibility: null }));
  render(<StatusStrip />);
  expect(document.body.textContent).toBe("Initialized");
});

it("does not present a loaded example as a fresh solve", () => {
  send(start("a", 1), rows("a", 2), finish());
  send(
    finish({
      job_id: "example:hda",
      seq: 12,
      rev: 4,
      kind: null,
      iterations: null,
      primal_infeasibility: null,
    }),
  );
  expect(state()).toMatchObject({
    lastSolve: null,
    iterations: [],
    solveStatus: "converged",
    resultsRev: 4,
  });
  render(<StatusStrip />);
  expect(document.body.textContent).toBe("");
});

it("recovers a missed outcome from the status, once, and stale after an edit", async () => {
  const failed = finish({
    status: "failed",
    termination_condition: "iterationLimit",
  });
  setStudio({ rev: 3, stateSeq: 3 });
  // Not while another job runs.
  serve({ last_finished: failed, active_job: { job_id: "b", stage: "primary" } });
  await refreshStatus();
  expect(state().lastSolve).toBeNull();

  serve({ last_finished: failed });
  await refreshStatus();
  expect(state()).toMatchObject({
    solveStatus: "failed",
    lastSolve: { status: "failed", termination: "iterationLimit", rev: 3 },
  });

  // Once per job: a dismissed notice stays dismissed.
  setStudio({ errorAction: null });
  await refreshStatus();
  expect(state().errorAction).toBeNull();
  // A run that has started since supersedes it.
  send(start("b", 20));
  serve({ last_finished: failed });
  await refreshStatus();
  expect(state().lastSolve?.status).toBe("failed");
  expect(state().solveStatus).toBeNull();

  // A new page that loads after an edit.
  for (const last_finished of [failed, finish()]) {
    setStudio({ ...initialState, rev: 4, stateSeq: 4 }, true);
    serve({ rev: 4, state_seq: 4, last_finished });
    await refreshStatus();
    expect(state()).toMatchObject({ solveStatus: null, errorAction: null });
    render(<StatusStrip />);
    expect(document.body.textContent).toBe(
      "Results out of date: edited since last solve",
    );
    cleanup();
  }
  expect(isStale(state())).toBe(true);
});

it("drops the outcome once a restored snapshot replaces its values", async () => {
  send(start("a", 1), finish());
  // Read before the finish: must not erase it.
  serve({ seq: 9, last_finished: null });
  await refreshStatus();
  expect(state().lastSolve?.status).toBe("converged");
  serve({ seq: 12, state_seq: 4, last_finished: null });
  await refreshStatus();
  expect(state()).toMatchObject({
    lastSolve: null,
    solveStatus: null,
    resultsRev: null,
  });
});

it("keeps saying a stopped run restored earlier values until the next edit", () => {
  send(start("a", 1), finish({ status: "timeout", termination_condition: "timeout" }));
  setStudio({ notice: null });
  render(<StatusStrip />);
  expect(document.body.textContent).toBe(
    "Timed out: earlier values were restored",
  );
  act(() => setStudio({ rev: 4 }));
  expect(document.body.textContent).toBe("");
});

const outOfDate = "Results out of date: edited since last solve";

describe.each(["cancelled", "timeout"] as const)("a %s run", (status) => {
  const stop = (change: Partial<SolveFinished> = {}) =>
    finish({ job_id: "b", seq: 30, status, rev: 4, state_seq: 4, ...change });
  /** The same event reaches a page live, after a gap, or from the status. */
  const paths: Record<string, (e: SolveFinished) => Promise<void> | void> = {
    live: (e) => {
      send(finish(), start("b", 20));
      setStudio({ rev: e.rev, stateSeq: e.state_seq });
      send(e);
    },
    "missed converged event": (e) => {
      setStudio({ rev: e.rev, stateSeq: e.state_seq });
      send(e);
    },
    reload: (e) => {
      setStudio({ rev: e.rev, stateSeq: e.state_seq });
      serve({ rev: e.rev, state_seq: e.state_seq, last_finished: e });
      return refreshStatus();
    },
  };
  const shown = (View: ComponentType) => {
    render(<View />);
    const text = document.body.textContent!;
    cleanup();
    return text;
  };

  it.each(Object.keys(paths))("warns by the solved revision: %s", async (path) => {
    await paths[path](stop({ results_rev: 3 }));
    expect(state()).toMatchObject({ resultsRev: 3, lastSolve: { status } });
    expect(shown(StatusStrip)).toBe(outOfDate);
    expect(shown(StreamTable)).toContain(outOfDate);
    // The reason stays next to the warning.
    const reason = status === "timeout" ? "Timed out" : "Stopped";
    expect(shown(SummaryReport)).toContain(outOfDate);
    expect(shown(SummaryReport)).toContain(reason);
    expect(shown(SolverChart)).toContain("Results out of date");
    expect(shown(SolverChart)).toContain(reason);

    // Unchanged since the solve.
    setStudio(initialState, true);
    await paths[path](stop({ results_rev: 4 }));
    expect(isStale(state())).toBe(false);
    expect(shown(StatusStrip)).toContain("earlier values were restored");
    expect(shown(StreamTable)).not.toContain("out of date");
  });

  it.each(Object.keys(paths))("has no solved values: %s", async (path) => {
    await paths[path](stop({ results_rev: null }));
    expect(state().resultsRev).toBeNull();
    expect(shown(StreamTable)).not.toContain("out of date");
  });

  it("keeps what the page knew when an older server omits the revision", async () => {
    await paths.live(stop());
    expect(state().resultsRev).toBe(3);
    setStudio(initialState, true);
    await paths.reload(stop());
    expect(state().resultsRev).toBeNull();
  });

  it("stays stale over repeated stops until a solve converges", async () => {
    await paths.reload(stop({ results_rev: 3 }));
    send(start("c", 40), stop({ job_id: "c", seq: 50, results_rev: 3 }));
    expect(shown(StatusStrip)).toBe(outOfDate);
    const solved = finish({ seq: 60, rev: 4, state_seq: 4, results_rev: 4 });
    send(solved);
    expect(isStale(state())).toBe(false);
    setStudio(initialState, true);
    await paths.reload(solved);
    expect(isStale(state())).toBe(false);
  });
});

it.each<[string, Partial<SolveFinished>, string, string]>([
  [
    "converged",
    {},
    "Converged · 5 iterations · primal infeasibility 5.8e-13 · 8.0 s",
    "",
  ],
  [
    "failed, iterate not loaded",
    { status: "failed", termination_condition: "iterationLimit" },
    "Did not converge: values shown are not a solution",
    "IPOPT reached its iteration limit. The final iterate was not loaded.",
  ],
  [
    "failed, iterate saved",
    {
      status: "infeasible",
      termination_condition: "locallyInfeasible",
      iterate_recovered: true,
    },
    "Did not converge: values shown are from before the run",
    "IPOPT found no feasible point nearby. The final iterate was saved for diagnosis, not loaded.",
  ],
  [
    "failed the solution checks",
    { status: "failed" },
    "Failed solution checks: values shown are from before the run",
    "IPOPT converged, but Studio rejected the result.",
  ],
  [
    "stopped during continuation",
    {
      status: "failed",
      termination_condition: "minStepLength",
      iterations: null,
    },
    "Did not converge: values shown are not a solution",
    "Continuation reached its smallest step before the target.",
  ],
  [
    "unknown termination",
    { status: "failed", termination_condition: "licensingProblems" },
    "Did not converge: values shown are not a solution",
    "Solver stopped: licensing problems.",
  ],
  [
    "cancelled",
    {
      status: "cancelled",
      termination_condition: "cancelled",
      primal_infeasibility: null,
    },
    "",
    "Earlier values were restored.",
  ],
])("explains a run that %s", (_, change, headline, reason) => {
  send(start("a", 1), rows("a", 2), finish(change));
  for (const View of [StatusStrip, SummaryReport, SolverChart]) {
    render(<View />);
    const text = document.body.textContent!;
    if (View !== SolverChart) expect(text).toContain(headline);
    if (View !== StatusStrip) expect(text).toContain(reason);
    // The rows here disagree with the outcome, so only the outcome may show.
    expect(text).not.toMatch(/Iteration 42\b/);
    // The report's "Solver" line and chart legend never call it a residual.
    expect(text).not.toMatch(/\bresidual\b/i);
    const sentences = text.match(/[^.:]*values (?:shown|were)[^.:]*/g) ?? [];
    expect(new Set(sentences).size).toBe(sentences.length);
    cleanup();
  }
});
