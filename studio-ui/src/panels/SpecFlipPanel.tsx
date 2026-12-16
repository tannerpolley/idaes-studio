import { useState, useEffect, useMemo } from "react";
import type {
  VariableInfo,
  PatchResult,
  FlowsheetOp,
  PatchRequest,
} from "../api/contracts";
import { api } from "../api/http";
import {
  useStudioStore,
  visibleProjection,
  patch,
  showError,
} from "../state/studioStore";
import { SourceLink } from "./ProjectFilesPanel";

function fields(v: VariableInfo) {
  return {
    fixed: v.fixed,
    value: String(v.value ?? ""),
    lb: String(v.lb ?? ""),
    ub: String(v.ub ?? ""),
  };
}
type Draft = ReturnType<typeof fields>;
export default function SpecFlipPanel() {
  const model = useStudioStore(visibleProjection),
    unit = useStudioStore((s) => s.selectedUnitId);
  return <Editor key={JSON.stringify([model?.rev, model?.state_seq, unit])} />;
}
function Editor() {
  const model = useStudioStore(visibleProjection);
  const {
    selectedUnitId: unit,
    activeJob,
    staleWhileRunning,
    paretoPreviewSnapshot,
    rev,
  } = useStudioStore();
  const [drafts, set] = useState<Record<string, Draft>>({}),
    [preview, display] = useState<PatchResult>(),
    [error, fail] = useState(""),
    [busy, save] = useState(false),
    [query, search] = useState(""),
    [shown, show] = useState(40);
  const locked = !!(
    busy ||
    activeJob ||
    staleWhileRunning ||
    paretoPreviewSnapshot ||
    rev !== model?.rev
  );
  const vars = (model?.variables ?? []).filter(
    (v) =>
      !unit ||
      v.name.startsWith("fs." + unit + ".") ||
      v.name.startsWith(unit + "."),
  );
  const filtered = vars.filter((v) =>
    v.name.toLowerCase().includes(query.toLowerCase()),
  );
  const ops = useMemo(() => {
    const changes: FlowsheetOp[] = [];
    for (const v of model?.variables ?? []) {
      const target = v.name,
        d = drafts[target],
        initial = fields(v);
      if (!d) continue;
      if (d.lb !== initial.lb || d.ub !== initial.ub)
        changes.push({
          op: "set_bounds",
          target,
          lb: d.lb === "" ? null : +d.lb,
          ub: d.ub === "" ? null : +d.ub,
        });
      if (d.fixed !== initial.fixed || d.value !== initial.value) {
        if (!d.fixed && d.value === initial.value)
          changes.push({ op: "unfix_spec", target });
        else if (!d.value) return null;
        else
          changes.push({
            op: "set_spec",
            target,
            value: +d.value,
            fixed: d.fixed,
          });
      }
    }
    return changes.length ? (changes as PatchRequest["ops"]) : undefined;
  }, [drafts, model]);
  useEffect(() => {
    if (!ops || locked) return;
    let valid = true;
    const timer = setTimeout(
      () =>
        api
          .patch({ expected_rev: rev, ops, dry_run: true })
          .then((r) => {
            if (valid) display(r);
          })
          .catch((e) => {
            if (valid) fail(String(e));
          }),
      150,
    );
    return () => {
      valid = false;
      clearTimeout(timer);
    };
  }, [ops, rev, locked]);
  function edit(next: Record<string, Draft>) {
    display(undefined);
    fail("");
    set(next);
  }
  return (
    <div className="sp">
      <input
        type="search"
        placeholder="Filter variables"
        aria-label="Filter variables"
        value={query}
        onChange={(e) => {
          search(e.target.value);
          show(40);
        }}
      />
      {Object.keys(drafts).length > 0 && (
        <div className="review" aria-live="polite">
          <strong>
            {preview
              ? "DOF " +
                (preview.dof_before ?? model?.dof) +
                " → " +
                (preview.dof_after ?? "—")
              : ops === null
                ? "Enter a value"
                : error || (ops ? "Checking specifications…" : "No changes")}
          </strong>
          {preview?.warnings?.map((w, i) => (
            <p className="uc" key={i}>
              {w}
            </p>
          ))}
          {preview?.errors?.map((e, i) => (
            <p className="oc" key={i}>
              {e.message}
            </p>
          ))}
          <div className="line">
            <button
              disabled={locked || !preview?.ok || !preview.dry_run || !ops}
              onClick={async () => {
                if (!ops) return;
                save(true);
                try {
                  await patch(...ops);
                  edit({});
                } catch (e) {
                  showError(e);
                } finally {
                  save(false);
                }
              }}
            >
              Commit
            </button>
            <button disabled={busy} onClick={() => edit({})}>
              Discard
            </button>
          </div>
        </div>
      )}
      <h3>
        {vars.length} variables · {vars.filter((v) => v.fixed).length} fixed
      </h3>
      {!vars.length && (
        <p>Select a unit with variables to edit its specifications.</p>
      )}
      {filtered.slice(0, shown).map((v) => {
        const d = drafts[v.name] ?? fields(v);
        const change = (part: Partial<Draft>) =>
          edit({ ...drafts, [v.name]: { ...d, ...part } });
        return (
          <div key={v.name} className="entry">
            <div className="line">
              <strong>{v.name}</strong>
              <button
                disabled={locked}
                aria-pressed={d.fixed}
                onClick={() => change({ fixed: !d.fixed })}
              >
                {d.fixed ? "Unfix" : "Fix"}
              </button>
            </div>
            <SourceLink {...v} />
            <div className="line">
              {(["value", "lb", "ub"] as const).map((key, i) => (
                <label key={key}>
                  {["Value", "Lower", "Upper"][i]}
                  <input
                    type="number"
                    step="any"
                    disabled={locked}
                    placeholder="—"
                    value={d[key]}
                    onChange={(e) => change({ [key]: e.target.value })}
                  />
                </label>
              ))}
            </div>
            <small>{v.units}</small>
          </div>
        );
      })}
      {filtered.length > shown && (
        <button onClick={() => show(shown + 40)}>
          Show more · {filtered.length - shown} remaining
        </button>
      )}
    </div>
  );
}
