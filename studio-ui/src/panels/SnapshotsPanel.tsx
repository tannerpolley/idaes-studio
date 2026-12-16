import { actorName, label, qualified } from "../utils/engineeringFormat";
import { useEffect, useState } from "react";
import { api } from "../api/http";
import type {
  SnapshotManageInput,
  SnapshotManageOutput,
} from "../api/contracts";
import { refreshModel, showError, useStudioStore } from "../state/studioStore";
export default function SnapshotsPanel() {
  const [items, set] = useState<SnapshotManageOutput>({}),
    [name, rename] = useState(""),
    [base, compare] = useState(""),
    [n, count] = useState(10),
    [busy, wait] = useState(false);
  const { activeJob, paretoPreviewSnapshot, staleWhileRunning, rev, stateSeq } =
    useStudioStore();
  const locked = !!(
    busy ||
    activeJob ||
    paretoPreviewSnapshot ||
    staleWhileRunning
  );
  useEffect(() => {
    let current = true;
    api
      .snapshots({ action: "list" })
      .then((r) => {
        if (current) set(r);
      })
      .catch(showError);
    return () => {
      current = false;
    };
  }, [rev, stateSeq]);
  async function run(input: SnapshotManageInput) {
    wait(true);
    try {
      const result = await api.snapshots(input);
      if (input.action === "diff") {
        set((s) => ({ ...s, diff: result.diff ?? [] }));
        return;
      }
      if (input.action === "restore") await refreshModel();
      rename("");
      compare("");
      set(await api.snapshots({ action: "list" }));
    } catch (e) {
      showError(e);
    } finally {
      wait(false);
    }
  }
  return (
    <div className="sp">
      <form
        className="line"
        onSubmit={(e) => {
          e.preventDefault();
          void run({ action: "save", name: name.trim() });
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
      <h3>Compare against</h3>
      <div className="line">
        <select
          aria-label="Baseline"
          value={base}
          onChange={(e) => compare(e.target.value)}
        >
          <option value="">Select…</option>
          {items.snapshots?.map((s) => (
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
      {items.diff && (
        <div className="entry">
          <strong>Variable changes</strong>
          {items.diff.map((d, i) => (
            <p key={i}>
              {Object.entries(d)
                .map(
                  ([k, v]) =>
                    label(k) + " " + (typeof v === "string" ? qualified(v) : v),
                )
                .join(" · ")}
            </p>
          ))}
          {!items.diff.length && " · No changes"}
        </div>
      )}
      {items.snapshots?.map((s) => (
        <div className="entry" key={s.name}>
          <strong>{label(s.name)}</strong>
          <p>
            {actorName(s.actor)} · {s.timestamp}
          </p>
          <div className="line">
            <button
              disabled={locked}
              onClick={() => run({ action: "restore", name: s.name })}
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
                run({
                  action: "diff",
                  name: s.name,
                  compare_to: base,
                  top_n: n,
                })
              }
            >
              Compare
            </button>
            <button
              disabled={locked}
              onClick={() =>
                confirm("Delete snapshot " + label(s.name) + "?") &&
                run({ action: "delete", name: s.name })
              }
            >
              Delete
            </button>
          </div>
        </div>
      ))}
    </div>
  );
}
