import { actorName, label, qualified } from "../utils/engineeringFormat";
import { useEffect, useState } from "react";
import { api } from "../api/http";
import type { SnapshotManageOutput, SnapshotMeta } from "../api/contracts";
import { restoreSnapshot, saveSnapshot } from "../state/commands";
import {
  isLocked,
  showError,
  useStudioStore,
  type LastSolve,
} from "../state/studioStore";
import { solveSummary } from "../utils/solve";
import "./snapshots.css";

function savedAt(timestamp: string) {
  const date = new Date(timestamp);
  return Number.isNaN(date.getTime())
    ? "Time unknown"
    : date.toLocaleString(undefined, {
        dateStyle: "medium",
        timeStyle: "short",
      });
}
const statuses = ["converged", "failed", "infeasible", "cancelled", "timeout"];
const compact = (value: number) => String(Number(value.toPrecision(5)));

/** The stored summary is free-form: read only the fields it actually has. */
function solveText({ solve_summary: summary, rev }: SnapshotMeta) {
  if (!summary) return "";
  const number = (...keys: string[]) => {
    const value = keys
      .map((k) => summary[k])
      .find((v) => typeof v === "number");
    return typeof value === "number" ? value : null;
  };
  const objective = number("objective");
  return [
    statuses.includes(String(summary.status)) &&
      solveSummary({
        kind: summary.kind === "initialize" ? "initialize" : "solve",
        status: summary.status as LastSolve["status"],
        rev,
        iterations: number("iterations"),
        termination: null,
        primalInfeasibility: number("maxResidual", "max_residual"),
        iterateRecovered: false,
        seconds: number("seconds", "solve_time_s"),
        message: null,
      }),
    objective != null && "objective " + compact(objective),
  ]
    .filter(Boolean)
    .join(" · ");
}

export default function SnapshotsPanel() {
  const [snapshots, setSnapshots] = useState<SnapshotMeta[]>([]),
    [diff, setDiff] = useState<SnapshotManageOutput["diff"]>(),
    [name, rename] = useState(""),
    [base, compare] = useState(""),
    [n, count] = useState(10),
    [confirming, confirm] = useState(""),
    [busy, wait] = useState(false);
  const { rev, stateSeq, pendingAction } = useStudioStore();
  const locked = useStudioStore(isLocked) || busy;
  // Saves and restores, from here or a shortcut, relist once they finish.
  useEffect(() => {
    if (pendingAction) return;
    let current = true;
    api
      .snapshots({ action: "list" })
      .then((r) => {
        if (current) setSnapshots(r.snapshots ?? []);
      })
      .catch(showError);
    return () => {
      current = false;
    };
  }, [rev, stateSeq, pendingAction]);
  async function run(work: () => Promise<unknown>) {
    wait(true);
    try {
      await work();
    } catch (e) {
      showError(e);
    } finally {
      wait(false);
    }
  }
  return (
    <div className="sp snapshots">
      <form
        className="line"
        onSubmit={(e) => {
          e.preventDefault();
          if (locked || !name.trim()) return;
          void run(async () => {
            if (await saveSnapshot(name)) rename("");
          });
        }}
      >
        <input
          aria-label="Snapshot name"
          placeholder="Snapshot name"
          value={name}
          onChange={(e) => rename(e.target.value)}
        />
        <button disabled={!name.trim() || locked}>Save</button>
      </form>
      {snapshots.length > 1 && (
        <>
          <h3>Compare against</h3>
          <div className="line">
            <select
              aria-label="Baseline"
              value={base}
              onChange={(e) => compare(e.target.value)}
            >
              <option value="">Select…</option>
              {snapshots.map((s) => (
                <option key={s.name} value={s.name}>
                  {label(s.name)}
                </option>
              ))}
            </select>
            <label>
              Top
              <input
                type="number"
                min={1}
                value={n}
                onChange={(e) => count(+e.target.value)}
              />
            </label>
          </div>
        </>
      )}
      {diff && (
        <div className="entry">
          <strong>Variable changes</strong>
          {diff.map((d, i) => (
            <p key={i}>
              {Object.entries(d)
                .map(
                  ([k, v]) =>
                    label(k) +
                    " " +
                    (typeof v === "string"
                      ? qualified(v)
                      : typeof v === "number"
                        ? compact(v)
                        : v),
                )
                .join(" · ")}
            </p>
          ))}
          {!diff.length && <p>No changes</p>}
        </div>
      )}
      {snapshots.map((s) => {
        const solve = solveText(s),
          specs = s.specs?.length;
        return (
          <div className="entry" key={s.name}>
            <strong>{label(s.name)}</strong>
            <p>
              {actorName(s.actor)} ·{" "}
              <time dateTime={s.timestamp}>{savedAt(s.timestamp)}</time>
              {!!specs &&
                ` · ${specs} ${specs === 1 ? "specification" : "specifications"}`}
            </p>
            {solve && <p className="snapshot-solve">{solve}</p>}
            {confirming === s.name ? (
              <div className="line">
                <span>Delete this snapshot?</span>
                <button
                  disabled={locked}
                  onClick={() =>
                    run(async () => {
                      await api.snapshots({ action: "delete", name: s.name });
                      confirm("");
                      if (base === s.name) compare("");
                      setSnapshots((list) =>
                        list.filter((item) => item.name !== s.name),
                      );
                    })
                  }
                >
                  Confirm delete
                </button>
                <button autoFocus onClick={() => confirm("")}>
                  Cancel
                </button>
              </div>
            ) : (
              <div className="line">
                <button
                  disabled={locked}
                  onClick={() => run(() => restoreSnapshot(s.name))}
                >
                  Restore
                </button>
                <button
                  disabled={
                    busy ||
                    !base ||
                    base === s.name ||
                    !Number.isInteger(n) ||
                    n < 1
                  }
                  onClick={() =>
                    run(async () => {
                      const result = await api.snapshots({
                        action: "diff",
                        name: base,
                        compare_to: s.name,
                        top_n: n,
                      });
                      setDiff(result.diff ?? []);
                    })
                  }
                >
                  Compare
                </button>
                <button disabled={locked} onClick={() => confirm(s.name)}>
                  Delete
                </button>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
