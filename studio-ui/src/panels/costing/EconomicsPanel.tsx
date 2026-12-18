import { useEffect, useRef, useState } from "react";
import {
  costing,
  CostError,
  type Packages,
  type CostingSpec,
  type Evaluation,
  type Study,
  type Tornado,
  type MonteCarlo,
} from "../../api/costing";
import { refreshModel, useStudioStore } from "../../state/studioStore";
import { Editor, preset } from "./Editor";
import { Results } from "./Results";
import { Studies, type StudyRun } from "./Studies";
import { friendly } from "./common";
import "./economics.css";

function contains(value: unknown, predicate: (v: unknown) => boolean): boolean {
  return (
    predicate(value) ||
    (!!value &&
      typeof value === "object" &&
      Object.values(value).some((child) => contains(child, predicate)))
  );
}
function message(e: unknown) {
  if (e instanceof CostError) {
    if (e.status === 409)
      return "The project changed or is busy. Your draft is preserved. Reload before retrying.";
    if (e.status === 422)
      return friendly(
        e.error.message,
        "Check the costing inputs and selected equipment.",
      );
  }
  return "Economics is unavailable. Try again.";
}
export function EconomicsPanel({ active }: { active: boolean }) {
  const { rev, activeJob, staleWhileRunning, paretoPreviewSnapshot } =
    useStudioStore();
  const [data, setData] = useState<Packages>(),
    [draft, setDraft] = useState<CostingSpec>(),
    [dirty, setDirty] = useState(false);
  const [pending, setPending] = useState(""),
    [error, setError] = useState(""),
    [expand, setExpand] = useState(true);
  const [reload, setReload] = useState(0),
    [generation, setGeneration] = useState(0);
  const [evaluation, setEvaluation] = useState<Evaluation>(),
    [study, setStudy] = useState<{
      request: StudyRun;
      result: Study | Tornado | MonteCarlo;
    }>();
  const operation = useRef<AbortController | null>(null);
  const keepDraft = useRef(false);
  const [conflict, setConflict] = useState(false);
  function invalidate() {
    setEvaluation(undefined);
    setStudy(undefined);
    setGeneration((x) => x + 1);
  }
  function change(next: CostingSpec) {
    setDraft(next);
    setDirty(true);
    invalidate();
    setError("");
  }
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    const confirmed = keepDraft.current;
    keepDraft.current = false;
    operation.current = controller;
    setPending("Loading packages…");
    setError("");
    if (data?.rev !== rev) invalidate();
    costing("packages", undefined, controller.signal)
      .then((next) => {
        if (controller.signal.aborted) return;
        if (next.rev < rev) {
          setError("Project data is out of date. Reload to continue.");
          return;
        }
        if (confirmed) setConflict(false);
        if (
          data?.rev !== next.rev ||
          JSON.stringify(data.costing) !== JSON.stringify(next.costing)
        ) {
          invalidate();
          if (dirty && JSON.stringify(next.costing) === JSON.stringify(draft)) {
            setDirty(false);
            setConflict(false);
            setDraft(next.costing ?? undefined);
          } else if (dirty) setConflict(!confirmed);
          else setDraft(next.costing ?? undefined);
        }
        setData(next);
        if (next.rev > rev)
          void refreshModel().catch(() => {
            if (!controller.signal.aborted)
              setError("Reload the project to continue.");
          });
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(message(e));
      })
      .finally(() => {
        if (!controller.signal.aborted) setPending("");
      });
    return () => operation.current?.abort();
  }, [active, rev, reload]);
  if (!active && !data) return null;
  const busy = !!(activeJob || staleWhileRunning || paretoPreviewSnapshot);
  const valid =
    draft &&
    Object.keys(draft.units).length > 0 &&
    draft.product.target &&
    data?.packages.some((x) => x.id === draft.package && x.available) &&
    ![draft.basis.cepci_base, draft.basis.cepci_target].some(
      (a) =>
        (a.value < 50 || a.value > 1500) && a.provenance === "illustrative",
    ) &&
    !contains(draft, (v) => typeof v === "number" && !Number.isFinite(v));
  const disabled = busy || !!pending || conflict || !valid || rev !== data?.rev;
  async function execute(action: "save" | "evaluate" | StudyRun) {
    if (!data || !draft || disabled) return;
    const controller = new AbortController(),
      signal = controller.signal;
    operation.current = controller;
    const input = { expected_rev: data.rev, costing: draft };
    setError("");
    setPending(action === "save" ? "Saving…" : "Calculating…");
    if (action === "evaluate") setEvaluation(undefined);
    else if (action !== "save") setStudy(undefined);
    try {
      if (action === "save") {
        const saved = await costing("save", input, signal);
        if (signal.aborted) return;
        setDirty(false);
        setDraft(saved.costing ?? undefined);
        invalidate();
        setData({ ...data, ...saved });
        await refreshModel();
        setReload((x) => x + 1);
      } else {
        const result =
          action === "evaluate"
            ? await costing("evaluate", input, signal)
            : await costing(action.key, action.input, signal);
        if (signal.aborted) return;
        if (result.rev !== useStudioStore.getState().rev) {
          setConflict(true);
          return;
        }
        if ("base" in result && action !== "evaluate") {
          setStudy({ request: action, result });
          setEvaluation(result.base);
        } else if ("kpis" in result) setEvaluation(result);
      }
    } catch (e) {
      if (!signal.aborted) {
        setError(message(e));
        if (e instanceof CostError && e.status === 409) {
          invalidate();
          setConflict(true);
        }
      }
    } finally {
      if (!signal.aborted) setPending("");
    }
  }
  const illustrative = contains(
    [draft, evaluation, study?.result],
    (v) => v === "illustrative",
  );
  return (
    <div className="tea">
      <div className="tea-tools">
        <button aria-expanded={expand} onClick={() => setExpand(!expand)}>
          Assumptions {expand ? "−" : "+"}
        </button>
        {draft && (
          <>
            <b>{dirty ? "Draft" : "Saved"}</b>
            {illustrative && <b className="tea-warn">Illustrative</b>}
            <button
              className="tea-primary"
              disabled={disabled}
              onClick={() => execute("evaluate")}
            >
              Evaluate
            </button>
            <button
              disabled={!dirty || disabled}
              onClick={() => execute("save")}
            >
              Save
            </button>
          </>
        )}
        <button disabled={!!pending} onClick={() => setReload((x) => x + 1)}>
          Reload
        </button>
      </div>
      {pending && <p role="status">{pending}</p>}
      {error && <p role="alert">{error}</p>}
      {conflict && (
        <div className="tea-tools">
          Review your draft against the current project.
          <button
            disabled={!!pending}
            onClick={() => {
              keepDraft.current = true;
              setError("");
              setReload((x) => x + 1);
            }}
          >
            Keep draft & reload
          </button>
          <button
            disabled={!!pending}
            onClick={() => {
              setConflict(false);
              setDirty(false);
              setDraft(data?.costing ?? undefined);
              invalidate();
              setReload((x) => x + 1);
            }}
          >
            Discard draft & reload
          </button>
        </div>
      )}
      {data &&
        (!draft ? (
          <div className="tea-empty">
            <h3>Economics &amp; TEA</h3>
            <p>
              No saved assumptions. Select equipment, define operations and
              choose a product to estimate costs.
            </p>
            <button
              className="tea-primary"
              disabled={!!pending}
              onClick={() => change(preset(data))}
            >
              Create illustrative draft
            </button>
          </div>
        ) : (
          <div className="tea-body">
            {expand && (
              <fieldset disabled={!!pending} className="tea-editor">
                <Editor data={data} draft={draft} set={change} />
              </fieldset>
            )}
            <div className="tea-results">
              <p>
                Steady-state screening · Mapped equipment and declared costs
                only. Check correlation limits. Uses saved process settings.
              </p>
              {busy && (
                <p>
                  Wait for jobs to finish and leave snapshot preview to apply
                  changes.
                </p>
              )}
              {!valid && (
                <p>
                  Choose an available package, map equipment, select product
                  flow and complete the assumptions.
                </p>
              )}
              {evaluation && evaluation.rev === rev ? (
                <Results result={evaluation} />
              ) : (
                <p>
                  Evaluate to see investment, annual costs and returns without
                  saving.
                </p>
              )}
              <fieldset disabled={!!pending}>
                <Studies
                  key={generation}
                  data={data}
                  draft={draft}
                  run={execute}
                  result={study?.result.rev === rev ? study.result : undefined}
                  clear={() => setStudy(undefined)}
                  disabled={disabled}
                />
              </fieldset>
            </div>
          </div>
        ))}
    </div>
  );
}
