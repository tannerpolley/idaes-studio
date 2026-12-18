import { useEffect, useState } from "react";
import {
  dynamics,
  type Config,
  type DynamicSpec,
  type Problem,
  type Run,
  type Seed,
  type Trial,
} from "../../api/dynamics";
import { setStudio, useStudioStore } from "../../state/studioStore";
import { message } from "../../utils/engineeringFormat";

export type DynamicsView = {
  trial?: DynamicSpec;
  snapshot?: string;
  seed?: Seed;
  run?: Run;
  pending?: "Previewing" | "Starting";
  error?: string;
  request?: symbol;
};
export function explain(error: unknown) {
  const problem = error as Problem;
  if (problem?.code === "REV_CONFLICT")
    return "The project changed. Review the current settings before running again.";
  if (problem?.code === "JOB_RUNNING")
    return "Another simulation is still running.";
  const reason = problem?.message;
  if (
    !problem?.code ||
    !reason ||
    /traceback|exception|\w+Error:|\b(?:API|MCP|JSON|schema|endpoint|patch|op)\b|idaes\.|m\.dual|properties\[0|_unit\b|\bfs\.[\w.]+\[[^\]]*\]\./i.test(
      reason,
    )
  )
    return "Could not complete this calculation. Check the steady state, equipment and trial settings.";
  return message(reason);
}
function update(change: DynamicsView) {
  setStudio((s) => ({ dynamics: { ...s.dynamics, ...change } }));
}
export function edit(change: DynamicsView) {
  update({
    ...change,
    seed: undefined,
    error: undefined,
    request: undefined,
    pending: undefined,
  });
}
export function launch(config: Config, action: "seed" | "run" | "step") {
  const { snapshot, trial } = useStudioStore.getState().dynamics;
  const input: Trial = {
    rev: config.rev,
    state_seq: config.state_seq,
    snapshot: snapshot || undefined,
    dynamic: trial,
  };
  const first = (trial ?? config.dynamic)?.disturbances[0];
  const request = Symbol();
  const finish = (change: DynamicsView) => {
    if (useStudioStore.getState().dynamics.request === request)
      update({ ...change, pending: undefined, request: undefined });
  };
  update({
    request,
    pending: action === "seed" ? "Previewing" : "Starting",
    error: undefined,
    seed: undefined,
  });
  if (action === "seed")
    void dynamics.seed(input).then(
      (seed) => finish({ seed }),
      (error) => finish({ error: explain(error) }),
    );
  else {
    const result =
      action === "step" && first
        ? dynamics.step({
            ...input,
            step: {
              type: "step",
              target: first.target,
              start: first.start,
              change: first.change,
            },
          })
        : dynamics.run(input);
    void result.then(
      (run) => finish({ run }),
      (error) => finish({ error: explain(error) }),
    );
  }
}

export function useDynamics() {
  const { rev, stateSeq, projection, dynamics: view } = useStudioStore();
  const hash = projection?.struct_hash;
  const [config, configure] = useState<Config>();
  const [names, setNames] = useState<string[]>([]);
  const [issue, setIssue] = useState<string>();
  const [retry, reload] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    configure(undefined);
    setIssue(undefined);
    dynamics.config(signal).then(
      (c) => {
        if (!signal.aborted) configure(c);
      },
      () => {
        if (!signal.aborted) setIssue("Could not load project settings.");
      },
    );
    dynamics.snapshots(signal).then(
      (data) => {
        if (!signal.aborted) setNames(data.snapshots?.map((s) => s.name) ?? []);
      },
      () => {
        if (!signal.aborted) setIssue("Could not load saved steady states.");
      },
    );
    return () => controller.abort();
  }, [rev, stateSeq, hash, retry]);
  const id = view.run?.status === "running" ? view.run.run_id : undefined;
  useEffect(() => {
    if (!id) return;
    const controller = new AbortController();
    const { signal } = controller;
    let timer: number;
    async function poll() {
      try {
        const run = await dynamics.trajectory({ run_id: id! }, signal);
        if (
          signal.aborted ||
          useStudioStore.getState().dynamics.run?.run_id !== id
        )
          return;
        if (run.run_id === id) {
          update({ run, error: undefined });
          if (run.status !== "running") return;
        }
      } catch (error) {
        const run = useStudioStore.getState().dynamics.run;
        if (
          signal.aborted ||
          !run ||
          run.run_id !== id ||
          run.status !== "running"
        )
          return;
        const problem = error as Problem;
        if (problem?.code) {
          update({
            run: { ...run, status: "failed", error: problem },
            error: explain(problem),
          });
          return;
        }
        update({
          error: "Connection interrupted. Retrying the latest results…",
        });
      }
      timer = window.setTimeout(poll, 300);
    }
    timer = window.setTimeout(poll, 300);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [id]);
  function stale(result: Seed | Run) {
    return (
      result.rev !== rev ||
      result.state_seq !== stateSeq ||
      (hash != null && hash !== result.struct_hash)
    );
  }
  return { view, config, names, issue, retry: () => reload(retry + 1), stale };
}
