import { unitChoices } from "../utils/unitSystem";
import {
  message,
  convert,
  unitName,
  label,
  qualified,
  isInternal,
  isKeySpec,
} from "../utils/engineeringFormat";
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
export default function SpecFlipPanel({
  engineeringOnly = false,
}: { engineeringOnly?: boolean } = {}) {
  const model = useStudioStore(visibleProjection),
    unit = useStudioStore((s) => s.selectedUnitId);
  return (
    <Editor
      engineeringOnly={engineeringOnly}
      key={JSON.stringify([model?.rev, model?.state_seq, unit])}
    />
  );
}
function Editor({ engineeringOnly }: { engineeringOnly: boolean }) {
  const model = useStudioStore(visibleProjection);
  const {
    selectedUnitId: unit,
    unitSystem,
    activeJob,
    staleWhileRunning,
    paretoPreviewSnapshot,
    rev,
  } = useStudioStore();
  const [editing, focus] = useState("");
  const [advanced, expand] = useState(false),
    [paths, technical] = useState(false),
    [displayUnits, choose] = useState<Record<string, string>>({});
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
  const filtered = vars.filter(
    (v) =>
      (advanced ||
        (!isInternal(v.name) && (unit || (v.fixed && isKeySpec(v.name))))) &&
      (qualified(v.name) + " " + v.name)
        .toLowerCase()
        .includes(query.toLowerCase()),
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
    <div className="sp specifications">
      <h3>
        {unit
          ? "Specifications"
          : advanced
            ? "All Flowsheet Variables"
            : "Flowsheet Key Specifications"}
      </h3>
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
              ? "Degrees of Freedom " +
                (preview.dof_before ?? model?.dof) +
                " → " +
                (preview.dof_after ?? "—")
              : ops === null
                ? "Enter a value"
                : message(error) ||
                  (ops ? "Checking specifications…" : "No changes")}
          </strong>
          {preview?.warnings?.map((w, i) => (
            <p className="uc" key={i}>
              {message(w)}
            </p>
          ))}
          {preview?.errors?.map((e, i) => (
            <p className="oc" key={i}>
              {message(e.message)}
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
      {!filtered.length && (
        <p>No matching specifications. Try showing advanced variables.</p>
      )}
      {filtered.slice(0, shown).map((v) => {
        const base = unitName(v.units),
          choices = unitChoices(v.units, unitSystem),
          selected = displayUnits[v.name] ?? choices[0];
        const name = unit ? label(v.name) : qualified(v.name);
        const d = drafts[v.name] ?? fields(v);
        const change = (part: Partial<Draft>) =>
          edit({ ...drafts, [v.name]: { ...d, ...part } });
        return (
          <div key={v.name} className="entry">
            <div className="line">
              <strong>{name}</strong>
              <select
                aria-label={name + " specification"}
                disabled={locked}
                value={d.fixed ? "Fixed" : "Calculated"}
                onChange={(e) => change({ fixed: e.target.value === "Fixed" })}
              >
                <option>Fixed</option>
                <option>Calculated</option>
              </select>
            </div>
            {paths && (
              <>
                <code>{v.name}</code>
                <SourceLink {...v} />
              </>
            )}
            <div className="line spec-values">
              {(["value", "lb", "ub"] as const).map((key, i) => {
                const n = convert(+d[key], base, selected);
                return (
                  <label key={key}>
                    {["Value", "Min", "Max"][i]}
                    <input
                      type="number"
                      step="any"
                      onFocus={() => focus(v.name + ":" + key)}
                      onBlur={() => focus("")}
                      disabled={locked}
                      placeholder="—"
                      value={
                        d[key] === ""
                          ? ""
                          : editing === v.name + ":" + key
                            ? n
                            : selected === "bar" && Number.isInteger(n)
                              ? n.toFixed(1)
                              : Number(n.toPrecision(6))
                      }
                      onChange={(e) =>
                        change({
                          [key]:
                            e.target.value === ""
                              ? ""
                              : String(
                                  convert(+e.target.value, selected, base),
                                ),
                        })
                      }
                    />
                  </label>
                );
              })}
              <label>
                Unit
                <select
                  aria-label={name + " unit"}
                  value={selected}
                  onChange={(e) =>
                    choose({ ...displayUnits, [v.name]: e.target.value })
                  }
                >
                  {choices.map((u) => (
                    <option key={u}>{u}</option>
                  ))}
                </select>
              </label>
            </div>
          </div>
        );
      })}
      {filtered.length > shown && (
        <button onClick={() => show(shown + 40)}>
          Show more · {filtered.length - shown} remaining
        </button>
      )}
      <label>
        <input
          type="checkbox"
          checked={advanced}
          onChange={(e) => expand(e.target.checked)}
        />
        Show advanced / internal variables
      </label>
      {!engineeringOnly && (
        <label>
          <input
            type="checkbox"
            checked={paths}
            onChange={(e) => technical(e.target.checked)}
          />
          Show technical paths
        </label>
      )}
    </div>
  );
}
