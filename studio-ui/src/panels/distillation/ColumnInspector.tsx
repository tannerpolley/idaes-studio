import { useEffect, useState, useRef } from "react";
import {
  getDistillationProfile,
  warmStartDistillationColumn,
  type Profile,
  type FugInput,
} from "../../api/distillation";
import { useStudioStore } from "../../state/studioStore";
import { Summary, describe } from "./Display";
import { StagePlot, StageTable } from "./StageViews";
import { Shortcut } from "./Shortcut";
import "./column.css";

export const isTrayColumn = (type?: string) =>
  type === "distillation:TrayColumn" ||
  type === "idaes.models_extra.column_models.tray_column:TrayColumn";
const views = [
  "Summary",
  "Temperature",
  "Composition",
  "Traffic",
  "K-Values",
  "Stage Table",
  "Shortcut & Warm Start",
] as const;
const notices = {
  failed: "Solve failed. Values are from an unsuccessful calculation.",
  unsolved: "Run a solve to obtain the stage profile.",
  unverified: "These values have not been verified by a current solve.",
  converged: "",
};

export function ColumnInspector({ unitId }: { unitId: string }) {
  const { rev, stateSeq, activeJob, staleWhileRunning, paretoPreviewSnapshot } =
    useStudioStore();
  const [view, setView] = useState<(typeof views)[number]>("Summary");
  const [reload, refresh] = useState(0),
    [result, setResult] = useState<{
      key: string;
      profile?: Profile;
      error?: string;
    }>();
  const [solving, setSolving] = useState(false),
    [notice, setNotice] = useState("");
  const solve = useRef<AbortController | null>(null);
  const key = JSON.stringify([unitId, rev, stateSeq, reload]);
  useEffect(() => {
    if (solving) return;
    const controller = new AbortController();
    getDistillationProfile(unitId, controller.signal)
      .then((profile) => {
        if (controller.signal.aborted) return;
        if (
          profile.column.unit_id !== unitId ||
          profile.rev < rev ||
          profile.state_seq < stateSeq
        )
          throw new Error(
            "Column values are out of date. Refresh the profile.",
          );
        setResult({ key, profile });
      })
      .catch((e) => {
        if (!controller.signal.aborted)
          setResult((previous) => ({
            key,
            profile: previous?.profile,
            error: describe(e.message),
          }));
      });
    return () => controller.abort();
  }, [unitId, rev, stateSeq, key, solving]);
  // A warm start publishes intermediate state changes before the final solve.
  useEffect(
    () => () => {
      solve.current?.abort();
    },
    [unitId],
  );
  const locked =
    solving || !!activeJob || staleWhileRunning || !!paretoPreviewSnapshot;
  async function warm(input: FugInput) {
    if (locked) return;
    const controller = (solve.current = new AbortController());
    setSolving(true);
    setNotice("");
    try {
      const out = await warmStartDistillationColumn(
        unitId,
        input,
        controller.signal,
      );
      if (controller.signal.aborted) return;
      setNotice(
        "Warm start and solve: " +
          out.status +
          ". " +
          (out.message ? describe(out.message) : ""),
      );
      if (out.profile?.column.unit_id === unitId)
        setResult({ key, profile: out.profile });
    } catch (e) {
      if (!controller.signal.aborted) setNotice(describe((e as Error).message));
    } finally {
      if (!controller.signal.aborted) {
        setSolving(false);
        refresh((n) => n + 1);
      }
    }
  }
  const profile =
    result?.profile?.column.unit_id === unitId ? result.profile : undefined;
  const error = result?.key === key && result.error;
  const refreshing = result?.key !== key;
  return (
    <div className="slot column-inspector">
      <div className="column-controls" role="group" aria-label="Column views">
        {views.map((v) => (
          <button key={v} aria-pressed={view === v} onClick={() => setView(v)}>
            {v}
          </button>
        ))}
      </div>
      {solving ? (
        <p role="status">Initializing and solving the column…</p>
      ) : (
        notice && <p role="status">{notice}</p>
      )}
      {error && (
        <p role="alert">
          {error}{" "}
          <button onClick={() => refresh((n) => n + 1)}>Refresh profile</button>
        </p>
      )}
      {!solving && !error && (!profile || refreshing) && (
        <p role="status">
          {profile ? "Refreshing stage profile…" : "Loading stage profile…"}
        </p>
      )}
      {profile && (
        <>
          {notices[profile.status] && (
            <p role="status">{notices[profile.status]}</p>
          )}
          {profile.warnings.map((w, i) => (
            <p key={i}>{describe(w)}</p>
          ))}
          {view === "Summary" ? (
            <Summary {...profile} />
          ) : view === "Shortcut & Warm Start" ? (
            <Shortcut
              key={unitId}
              profile={profile}
              locked={locked || refreshing || !!error}
              warm={warm}
            />
          ) : !profile.stages.length ? (
            <p>No stage values available.</p>
          ) : view === "Stage Table" ? (
            <StageTable {...profile} />
          ) : (
            <StagePlot key={view} view={view} profile={profile} />
          )}
        </>
      )}
    </div>
  );
}
