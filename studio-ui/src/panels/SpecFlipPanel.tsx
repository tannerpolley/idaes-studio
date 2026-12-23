import { isPackageVariable, isTemperatureSpan } from "../utils/specs";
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
import { useState, useEffect, useMemo, useRef, useCallback } from "react";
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
  setSpecDraft,
  clearSpecDraft,
  clearSpecDrafts,
  setDisplayUnit,
  isLocked,
  type SpecDraft,
} from "../state/studioStore";
import { parseError } from "../utils/errors";
import {
  fixedLimitComponents,
  fixedLimitViolation,
  hasFixedLimitViolation,
} from "../utils/limitWarnings";
import { SourceLink } from "./ProjectFilesPanel";

function fields(v: VariableInfo): Required<SpecDraft> {
  return {
    fixed: v.fixed,
    value: String(v.value ?? ""),
    lb: String(v.lb ?? ""),
    ub: String(v.ub ?? ""),
  };
}

function resolvedDraft(
  v: VariableInfo,
  d?: SpecDraft,
): Required<SpecDraft> {
  const initial = fields(v);
  if (!d) return initial;
  return {
    fixed: d.fixed ?? initial.fixed,
    value: d.value ?? initial.value,
    lb: d.lb ?? initial.lb,
    ub: d.ub ?? initial.ub,
  };
}

function formatInputNum(n: number, unit: string) {
  return unit === "bar" && Number.isInteger(n)
    ? n.toFixed(1)
    : String(Number(n.toPrecision(6)));
}

function formatCompactBound(n: number) {
  return String(Number(n.toPrecision(4)));
}

function formatWarnNum(n: number) {
  return String(Number(n.toPrecision(6)));
}

// Browsers report unfinished numbers such as "1e" as "", so React cannot tell
// that the visible text needs replacing.
function clearIncomplete(el: HTMLInputElement | HTMLSelectElement) {
  if (el.validity.badInput) el.value = "";
}

function belongsToUnit(name: string, unit: string) {
  return name.startsWith("fs." + unit + ".") || name.startsWith(unit + ".");
}

export default function SpecFlipPanel({
  engineeringOnly = false,
}: { engineeringOnly?: boolean } = {}) {
  const model = useStudioStore(visibleProjection);
  const storeProjection = useStudioStore((s) => s.projection);
  const storeDiagnostics = useStudioStore((s) => s.diagnostics);
  const manifest = useStudioStore((s) => s.manifest);
  const unit = useStudioStore((s) => s.selectedUnitId);
  const unitSystem = useStudioStore((s) => s.unitSystem);
  const rev = useStudioStore((s) => s.rev);
  const drafts = useStudioStore((s) => s.specDrafts);
  const displayUnits = useStudioStore((s) => s.displayUnits);
  const storeLocked = useStudioStore(isLocked);
  const diagnostics =
    model === storeProjection
      ? (storeDiagnostics ?? model?.diagnostics)
      : model?.diagnostics;
  const limitComponents = useMemo(
    () => (diagnostics ? fixedLimitComponents(diagnostics) : null),
    [diagnostics],
  );
  const isSavedLimitViolation = (v: VariableInfo) =>
    limitComponents ? limitComponents.has(v.name) : hasFixedLimitViolation(v);

  // The focused number field. `text` is shown verbatim while the model-unit
  // draft still equals `draft`, the value that text produced.
  const [editing, focus] = useState<{
    field: string;
    text?: string;
    draft?: string;
  } | null>(null);
  const [advanced, expand] = useState(false);
  const [paths, technical] = useState(false);
  const [expandedLimits, setExpandedLimits] = useState<Record<string, boolean>>(
    {},
  );
  const [previewState, setPreviewState] = useState<{
    key: string;
    result?: PatchResult;
    error?: string;
  } | null>(null);
  const [busy, save] = useState(false);
  const [query, search] = useState("");
  const [shown, show] = useState(40);

  const locked = storeLocked || busy || rev !== model?.rev;

  const vars = (model?.variables ?? []).filter(
    (v) => !unit || belongsToUnit(v.name, unit),
  );
  const filtered = vars.filter(
    (v) =>
      (advanced ||
        isSavedLimitViolation(v) ||
        (!isInternal(v.name) && (unit || (v.fixed && isKeySpec(v.name))))) &&
      (qualified(v.name) + " " + v.name)
        .toLowerCase()
        .includes(query.toLowerCase()),
  );

  const ops = useMemo(() => {
    const changes: FlowsheetOp[] = [];
    for (const v of model?.variables ?? []) {
      const target = v.name;
      const d = drafts[target];
      if (!d) continue;
      const initial = fields(v);
      const effective = resolvedDraft(v, d);
      const boundsChanged =
        (d.lb !== undefined && effective.lb !== initial.lb) ||
        (d.ub !== undefined && effective.ub !== initial.ub);
      if (boundsChanged)
        changes.push({
          op: "set_bounds",
          target,
          lb: effective.lb === "" ? null : +effective.lb,
          ub: effective.ub === "" ? null : +effective.ub,
        });
      const fixedChanged =
        d.fixed !== undefined && effective.fixed !== initial.fixed;
      const valueChanged =
        d.value !== undefined && effective.value !== initial.value;
      if (fixedChanged || valueChanged) {
        if (!effective.fixed && !valueChanged)
          changes.push({ op: "unfix_spec", target });
        else if (!effective.value) return null;
        else
          changes.push({
            op: "set_spec",
            target,
            value: +effective.value,
            fixed: effective.fixed,
          });
      }
    }
    return changes.length ? (changes as PatchRequest["ops"]) : undefined;
  }, [drafts, model]);

  const opsKey = ops ? JSON.stringify({ rev, ops }) : "";
  const preview =
    previewState?.key === opsKey ? previewState.result : undefined;
  const error = previewState?.key === opsKey ? (previewState.error ?? "") : "";

  const activeOpsKeyRef = useRef(opsKey);
  const dryRunStartedKeyRef = useRef("");
  const pendingCommitKeyRef = useRef("");
  const debounceTimerRef = useRef<number | undefined>(undefined);

  useEffect(() => {
    activeOpsKeyRef.current = opsKey;
    if (!opsKey) {
      dryRunStartedKeyRef.current = "";
      pendingCommitKeyRef.current = "";
    }
  }, [opsKey]);

  const commitOps = useCallback(
    async (targetOps: PatchRequest["ops"]) => {
      if (busy) return;
      save(true);
      try {
        await patch(...targetOps);
        clearSpecDrafts();
        setPreviewState(null);
      } catch (e) {
        showError(e);
      } finally {
        save(false);
      }
    },
    [busy],
  );

  const runDryRun = useCallback(
    (key: string, runRev: number, runOps: PatchRequest["ops"]) => {
      if (!key || dryRunStartedKeyRef.current === key) return;
      if (debounceTimerRef.current !== undefined) {
        window.clearTimeout(debounceTimerRef.current);
        debounceTimerRef.current = undefined;
      }
      dryRunStartedKeyRef.current = key;
      api
        .patch({ expected_rev: runRev, ops: runOps, dry_run: true })
        .then((r) => {
          if (activeOpsKeyRef.current !== key) return;
          setPreviewState({ key, result: r });
          if (pendingCommitKeyRef.current === key) {
            pendingCommitKeyRef.current = "";
            if (r.ok && r.dry_run) {
              void commitOps(runOps);
            }
          }
        })
        .catch((e) => {
          if (activeOpsKeyRef.current !== key) return;
          pendingCommitKeyRef.current = "";
          setPreviewState({ key, error: parseError(e).text });
        });
    },
    [commitOps],
  );

  useEffect(() => {
    if (!ops || !opsKey || locked) return;
    if (dryRunStartedKeyRef.current === opsKey) return;
    debounceTimerRef.current = window.setTimeout(
      () => runDryRun(opsKey, rev, ops),
      150,
    );
    return () => {
      if (debounceTimerRef.current !== undefined) {
        window.clearTimeout(debounceTimerRef.current);
        debounceTimerRef.current = undefined;
      }
    };
  }, [ops, opsKey, rev, locked, runDryRun]);

  function updateDraft(v: VariableInfo, part: Partial<SpecDraft>) {
    pendingCommitKeyRef.current = "";
    const initial = fields(v);
    const next: SpecDraft = { ...(drafts[v.name] ?? {}) };
    for (const key of ["fixed", "value", "lb", "ub"] as const) {
      if (!(key in part)) continue;
      const val = part[key];
      if (val === undefined || val === initial[key]) {
        delete next[key];
      } else {
        (next as Record<string, unknown>)[key] = val;
      }
    }
    if (Object.keys(next).length === 0) {
      clearSpecDraft(v.name);
    } else {
      setSpecDraft(v.name, next);
    }
  }

  function handleFieldKeyDown(
    e: React.KeyboardEvent<HTMLInputElement | HTMLSelectElement>,
    v: VariableInfo,
    key: keyof SpecDraft,
  ) {
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      updateDraft(v, { [key]: undefined });
      clearIncomplete(e.currentTarget);
      focus(null);
      return;
    }
    if (e.key === "Enter" && e.currentTarget.tagName === "INPUT") {
      e.preventDefault();
      if (e.currentTarget.validity.badInput) return;
      if (!ops || !opsKey || locked) return;
      if (preview?.ok && preview.dry_run) {
        void commitOps(ops);
      } else if (!preview && !error) {
        pendingCommitKeyRef.current = opsKey;
        runDryRun(opsKey, rev, ops);
      }
    }
  }

  function numberField(
    v: VariableInfo,
    key: "value" | "lb" | "ub",
    selected: string,
  ) {
    const base = unitName(v.units);
    const field = [v.name, key, selected].join(":");
    const current = resolvedDraft(v, drafts[v.name])[key];
    const active = editing?.field === field ? editing : null;
    const shown = convert(+current, base, selected);
    const edit = (e: React.FormEvent<HTMLInputElement>) => {
      const el = e.currentTarget;
      const text = el.value;
      // An empty limit means "no limit", so unfinished text such as "1e"
      // keeps the existing limit instead.
      const draft =
        text !== ""
          ? String(convert(+text, selected, base))
          : key !== "value" && el.validity.badInput
            ? fields(v)[key]
            : "";
      focus({ field, text, draft });
      updateDraft(v, { [key]: draft });
    };
    return {
      type: "number",
      step: "any",
      disabled: locked,
      placeholder: "—",
      value:
        active?.text !== undefined && active.draft === current
          ? active.text
          : current === ""
            ? ""
            : active
              ? Number(shown.toPrecision(12))
              : formatInputNum(shown, selected),
      onFocus: () => focus({ field }),
      onBlur: (e: React.FocusEvent<HTMLInputElement>) => {
        clearIncomplete(e.currentTarget);
        focus(null);
      },
      // React skips onChange between unfinished and empty text, both of which
      // browsers report as "". onInput still sees that change.
      onInput: edit,
      onChange: edit,
      onKeyDown: (e: React.KeyboardEvent<HTMLInputElement>) =>
        handleFieldKeyDown(e, v, key),
    };
  }

  const draftKeys = Object.keys(drafts);
  const draftCount = draftKeys.length;
  const otherUnitCount = unit
    ? draftKeys.filter((k) => !belongsToUnit(k, unit)).length
    : 0;

  return (
    <div className="sp specifications">
      <div className="spec-body">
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
        {!filtered.length && (
          <p>No matching specifications. Try showing advanced variables.</p>
        )}
        {filtered.slice(0, shown).map((v) => {
          const base = unitName(v.units);
          const choices = isTemperatureSpan(
            v.name,
            v.units,
            isPackageVariable(v.name, manifest, model),
          )
            ? [base]
            : unitChoices(v.units, unitSystem);
          const selected = displayUnits[v.name] ?? choices[0];
          const name = unit ? label(v.name) : qualified(v.name);
          const hasDraft = Object.hasOwn(drafts, v.name);
          const d = resolvedDraft(v, drafts[v.name]);
          const limitsOpen = !!expandedLimits[v.name];

          const valNum = d.value === "" ? NaN : Number(d.value);
          const lbNum = d.lb === "" ? NaN : Number(d.lb);
          const ubNum = d.ub === "" ? NaN : Number(d.ub);

          const checkSavedViolation =
            d.fixed && (!limitComponents || limitComponents.has(v.name));
          let boundWarning: string | null = null;
          if ((hasDraft || checkSavedViolation) && Number.isFinite(valNum)) {
            const violation = fixedLimitViolation(valNum, lbNum, ubNum);
            if (violation) {
              boundWarning =
                (violation.side === "below"
                  ? "Below minimum "
                  : "Above maximum ") +
                formatWarnNum(convert(violation.limit, base, selected)) +
                (selected !== "—" ? " " + selected : "");
            }
          }

          const hasBounds = d.lb !== "" || d.ub !== "";
          const lbDisplay =
            d.lb !== ""
              ? formatCompactBound(convert(lbNum, base, selected))
              : "";
          const ubDisplay =
            d.ub !== ""
              ? formatCompactBound(convert(ubNum, base, selected))
              : "";
          const limitsLabel =
            d.lb !== "" && d.ub !== ""
              ? lbDisplay +
                (lbDisplay.startsWith("-") || ubDisplay.startsWith("-")
                  ? " to "
                  : "–") +
                ubDisplay
              : d.lb !== ""
                ? "≥ " + lbDisplay
                : d.ub !== ""
                  ? "≤ " + ubDisplay
                  : "Limits";

          return (
            <div
              key={v.name}
              className={"entry spec-row" + (hasDraft ? " has-draft" : "")}
            >
              <div className="line spec-head">
                <strong title={name}>{name.replaceAll(" ·", "\u00a0·")}</strong>
                <select
                  aria-label={name + " specification"}
                  disabled={locked}
                  value={d.fixed ? "Fixed" : "Calculated"}
                  onChange={(e) =>
                    updateDraft(v, { fixed: e.target.value === "Fixed" })
                  }
                  onKeyDown={(e) => handleFieldKeyDown(e, v, "fixed")}
                >
                  <option>Fixed</option>
                  <option>Calculated</option>
                </select>
              </div>
              {paths && (
                <div className="spec-path">
                  <code>{v.name}</code>
                  <SourceLink {...v} />
                </div>
              )}
              <div className="spec-controls">
                <input
                  {...numberField(v, "value", selected)}
                  aria-label="Value"
                  aria-invalid={boundWarning ? "true" : undefined}
                />
                {choices.length <= 1 ? (
                  <span
                    className="spec-unit-static"
                    aria-label={name + " unit"}
                  >
                    {selected}
                  </span>
                ) : (
                  <select
                    aria-label={name + " unit"}
                    value={selected}
                    onChange={(e) => setDisplayUnit(v.name, e.target.value)}
                  >
                    {choices.map((u) => (
                      <option key={u}>{u}</option>
                    ))}
                  </select>
                )}
                <button
                  type="button"
                  className={
                    "spec-limits-toggle" + (hasBounds ? " has-bounds" : "")
                  }
                  aria-expanded={limitsOpen}
                  aria-label={name + " limits"}
                  title="Edit minimum and maximum limits"
                  onClick={() =>
                    setExpandedLimits((cur) => ({
                      ...cur,
                      [v.name]: !cur[v.name],
                    }))
                  }
                >
                  {limitsLabel}
                </button>
              </div>
              {boundWarning && (
                <p className="spec-warn uc" role="status">
                  {boundWarning}
                </p>
              )}
              <div className="spec-limits" hidden={!limitsOpen}>
                {(["lb", "ub"] as const).map((key) => (
                  <label key={key}>
                    {key === "lb" ? "Min" : "Max"}
                    <input {...numberField(v, key, selected)} />
                  </label>
                ))}
              </div>
            </div>
          );
        })}
        {filtered.length > shown && (
          <button type="button" onClick={() => show(shown + 40)}>
            Show more · {filtered.length - shown} remaining
          </button>
        )}
        <div className="spec-toggles">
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
      </div>
      {draftCount > 0 && (
        <div className="review spec-commit-bar" aria-live="polite">
          <div className="spec-commit-meta">
            <span>
              {draftCount} uncommitted {draftCount === 1 ? "edit" : "edits"}
              {otherUnitCount > 0 && ` · ${otherUnitCount} on other equipment`}
            </span>
          </div>
          <strong>
            {preview
              ? "Degrees of Freedom " +
                (preview.dof_before ?? model?.dof) +
                " → " +
                (preview.dof_after ?? "—")
              : ops === null
                ? "Enter a value"
                : error || (ops ? "Checking specifications…" : "No changes")}
          </strong>
          {preview?.warnings?.map((w, i) => (
            <p className="uc" key={i}>
              {message(w)}
            </p>
          ))}
          {preview?.errors?.map((e, i) => (
            <p className="oc" key={i}>
              {parseError(e).text}
            </p>
          ))}
          <div className="line">
            <button
              type="button"
              disabled={locked || !preview?.ok || !preview.dry_run || !ops}
              onClick={() => {
                if (ops) void commitOps(ops);
              }}
            >
              Commit
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                pendingCommitKeyRef.current = "";
                setPreviewState(null);
                clearSpecDrafts();
              }}
            >
              Discard
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
