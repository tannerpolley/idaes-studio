import { useEffect, useRef, useState } from "react";
import { api } from "../api/http";
import type { FlowsheetOp, PatchResult, VariableInfo } from "../api/contracts";
import {
  useStudioStore,
  valuesLabel,
  visibleProjection,
  patch,
  showError,
} from "../state/studioStore";
import { formatStreamName, label, message } from "../utils/engineeringFormat";
import { parseError } from "../utils/errors";
import {
  fixedLimitComponents,
  fixedLimitViolation,
  hasFixedLimitViolation,
} from "../utils/limitWarnings";
import {
  displayUnit,
  fromDisplay,
  toDisplay,
  formatQuantity,
} from "../utils/unitSystem";
import { endpoint, energyName, graphOf } from "./graph";
import SpecFlipPanel from "../panels/SpecFlipPanel";

export function CalculationParameters({ close }: { close?: () => void } = {}) {
  const selection = useSelection();
  const { model, arc, energy, system } = selection;
  if (!arc && !energy) return close ? null : <SpecFlipPanel engineeringOnly />;
  return (
    <Conditions
      selection={selection}
      key={JSON.stringify([
        arc?.name,
        energy?.id,
        model?.rev,
        model?.state_seq,
        system,
      ])}
      close={close}
    />
  );
}

function Conditions({
  close,
  selection,
}: {
  close?: () => void;
  selection: ReturnType<typeof useSelection>;
}) {
  const { arc, energy, model, diagnostics, system, equipment, graph, locked } =
    selection;
  const state = useStudioStore(valuesLabel);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [preview, setPreview] = useState<PatchResult>();
  const [error, fail] = useState("");
  const [busy, save] = useState(false);
  const source = arc && endpoint(arc.source)[0];
  const feed = /(?:^|[:.])Feed$/i.test(
    (
      equipment.find((u) => u.name === source) ??
      graph.units.find((u) => u.name === source)
    )?.type_id ?? "",
  );
  const limitComponents = diagnostics
    ? fixedLimitComponents(diagnostics)
    : null;
  const isSavedLimitViolation = (v: VariableInfo) =>
    limitComponents ? limitComponents.has(v.name) : hasFixedLimitViolation(v);
  const duty =
    energy && model?.variables?.find((v) => v.name === energy.variable);
  const [fixed, fix] = useState(!!duty?.fixed);
  const rows = (() => {
    if (energy)
      return [
        {
          key: energy.kind,
          title: energyName(energy),
          variable: duty,
          value: duty?.value,
          raw: duty?.units ?? "W",
        },
      ];
    const base = ["temperature", "pressure", "flow_mol", "vapor_frac"].map(
      (key) => {
        const matches = feed
          ? (model?.variables?.filter(
              (v) =>
                endpoint(v.name)[0] === source &&
                v.name
                  .replace(/\[[^\]]*\]$/, "")
                  .split(".")
                  .at(-1) === key,
            ) ?? [])
          : [];
        const variable = matches.find((v) => v.fixed) ?? matches[0];
        return {
          key,
          title: label(key),
          variable,
          value: variable?.value ?? arc?.stream?.values?.[key],
          raw: variable?.units ?? arc?.stream?.units?.[key],
        };
      },
    );
    if (!feed || !source) return base;
    const seen = new Set(
      base.flatMap((r) => (r.variable ? [r.variable.name] : [])),
    );
    const extra = (model?.variables ?? [])
      .filter(
        (v) =>
          endpoint(v.name)[0] === source &&
          !seen.has(v.name) &&
          v.fixed &&
          isSavedLimitViolation(v),
      )
      .map((v) => ({
        key: v.name,
        title: label(v.name),
        variable: v,
        value: v.value,
        raw: v.units,
      }));
    return [...base, ...extra];
  })();
  const changes: FlowsheetOp[] = [];
  let invalid = false;
  for (const { key, variable, raw, value } of rows) {
    if (!variable) continue;
    const target = energy?.target ?? variable.name;
    if (energy && !fixed) {
      if (variable.fixed) changes.push({ op: "unfix_spec", target });
      continue;
    }
    if (draft[key] === undefined && (!energy || variable.fixed)) continue;
    const next =
      draft[key] === undefined
        ? value
        : draft[key] === ""
          ? null
          : fromDisplay(+draft[key], displayUnit(raw, system), raw);
    if (next == null || !Number.isFinite(next)) invalid = true;
    else changes.push({ op: "set_spec", target, value: next, fixed: true });
  }
  const request =
    !invalid && changes.length && !locked
      ? JSON.stringify({
          expected_rev: model?.rev,
          ops: changes,
          dry_run: true,
        })
      : "";
  useEffect(() => {
    if (!request) return;
    let live = true;
    const timer = setTimeout(
      () =>
        void api
          .patch(JSON.parse(request))
          .then((r) => {
            if (live) setPreview(r);
          })
          .catch((e) => {
            if (live) fail(parseError(e).text);
          }),
      150,
    );
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [request]);
  function reset() {
    setPreview(undefined);
    fail("");
  }
  const rowViews = rows.map(({ key, title, variable, raw, value }) => {
    const shown =
      value == null
        ? ""
        : String(Number(toDisplay(value, raw, system).toPrecision(12)));
    const open = !!(
      variable &&
      (energy ? fixed : variable.fixed || draft[key] !== undefined)
    );
    const unit = displayUnit(raw, system);
    const draftValue = draft[key];
    const drafted =
      draftValue !== undefined || (!!energy && fixed !== !!variable?.fixed);
    let limitText: string | null = null;
    if (
      open &&
      variable &&
      (drafted || !limitComponents || limitComponents.has(variable.name))
    ) {
      const modelValue =
        draftValue === undefined
          ? value
          : draftValue === ""
            ? null
            : fromDisplay(+draftValue, unit, raw);
      const violation = fixedLimitViolation(
        modelValue,
        variable.lb,
        variable.ub,
      );
      if (violation) {
        limitText =
          (violation.side === "below" ? "Below minimum " : "Above maximum ") +
          String(
            Number(toDisplay(violation.limit, raw, system).toPrecision(6)),
          ) +
          (unit !== "—" ? " " + unit : "");
      }
    }
    return {
      key,
      title,
      variable,
      raw,
      value,
      shown,
      open,
      unit,
      draftValue,
      limitText,
    };
  });
  const inlineWarnedTargets = new Set<string>();
  for (const row of rowViews) {
    if (row.open && row.limitText && row.variable) {
      inlineWarnedTargets.add(row.variable.name);
      if (energy?.target) {
        inlineWarnedTargets.add(energy.target);
        inlineWarnedTargets.add(
          energy.target.startsWith("fs.")
            ? energy.target
            : `fs.${energy.target}`,
        );
      }
    }
  }
  const editable = rowViews.some((r) => r.variable);
  const previewWarnings = (preview?.warnings ?? []).filter((w) => {
    if (/degrees?\s+of\s+freedom/i.test(w)) return false;
    const target = w.match(
      /^\s*(fs\.[\w]+(?:\[[^\]]*\])?(?:\.[\w]+(?:\[[^\]]*\])?)*)(?=\s|$)/,
    )?.[1];
    if (target && inlineWarnedTargets.has(target)) return false;
    return true;
  });
  return (
    <div className="sp stream-conditions">
      <strong>
        {energy ? energyName(energy) : arc && formatStreamName(arc.name)}
      </strong>
      {energy && duty ? (
        <select
          aria-label={energyName(energy) + " specification"}
          disabled={locked || busy}
          value={fixed ? "Fixed" : "Calculated"}
          onChange={(e) => {
            reset();
            fix(e.target.value === "Fixed");
          }}
        >
          <option>Fixed</option>
          <option>Calculated</option>
        </select>
      ) : (
        !editable && (
          <span className={state ? "values-state" : undefined}>
            {state ?? "Calculated"}
          </span>
        )
      )}
      {rowViews.map(
        ({
          key,
          title,
          variable,
          raw,
          value,
          shown,
          open,
          unit,
          draftValue,
          limitText,
        }) => {
          if (!open)
            return (
              <div className="condition" key={key}>
                {title}
                <span>
                  {formatQuantity(value, raw, system)}
                  {variable && !energy && (
                    <button
                      aria-label={"Specify " + title}
                      disabled={locked || busy}
                      onClick={() => {
                        reset();
                        setDraft({ ...draft, [key]: shown });
                      }}
                    >
                      Specify
                    </button>
                  )}
                </span>
              </div>
            );
          return (
            <div className="condition-row" key={key}>
              <label className="condition">
                {title}
                <span>
                  <input
                    type="number"
                    aria-label={title}
                    aria-invalid={limitText ? "true" : undefined}
                    step="any"
                    disabled={locked || busy}
                    value={draftValue ?? shown}
                    onChange={(e) => {
                      reset();
                      setDraft({ ...draft, [key]: e.target.value });
                    }}
                  />
                  {unit}
                </span>
              </label>
              {limitText && (
                <p className="spec-warn uc" role="status">
                  {limitText}
                </p>
              )}
            </div>
          );
        },
      )}
      {editable && (
        <>
          <output aria-live="polite">
            {error ||
              (preview
                ? preview.ok
                  ? "Degrees of Freedom " +
                    (preview.dof_before ?? model?.dof) +
                    " → " +
                    (preview.dof_after ?? "—")
                  : parseError(preview.errors?.[0] ?? "Edit rejected").text
                : invalid
                  ? "Enter a value"
                  : request
                    ? "Checking specifications…"
                    : "")}
            {preview?.ok &&
              previewWarnings.map((w, i) => (
                <p className="spec-warn uc" key={i}>
                  {message(w)}
                </p>
              ))}
          </output>
          <div className="condition-actions">
            <button
              disabled={!request || !preview?.ok || !preview.dry_run || busy}
              onClick={async () => {
                save(true);
                try {
                  await patch(...(changes as [FlowsheetOp, ...FlowsheetOp[]]));
                  reset();
                  setDraft({});
                  close?.();
                } catch (e) {
                  showError(e);
                } finally {
                  save(false);
                }
              }}
            >
              Apply
            </button>
            {!!Object.keys(draft).length && (
              <button
                disabled={busy}
                onClick={() => {
                  reset();
                  setDraft({});
                }}
              >
                Reset
              </button>
            )}
          </div>
        </>
      )}
    </div>
  );
}
export function StreamPopover({
  close,
  x,
  y,
}: {
  close: () => void;
  x: number;
  y: number;
}) {
  const ref = useRef<HTMLElement>(null);
  useEffect(() => ref.current?.focus(), []);
  return (
    <section
      ref={ref}
      tabIndex={-1}
      className="stream-popover"
      role="dialog"
      aria-label="Stream conditions"
      style={{ left: x, top: y }}
      onKeyDown={(e) => {
        if (e.key === "Escape") close();
      }}
    >
      <button aria-label="Close stream conditions" onClick={close}>
        ×
      </button>
      <CalculationParameters close={close} />
    </section>
  );
}

export function useSelection() {
  const state = useStudioStore(),
    model = visibleProjection(state);
  const graph = graphOf(model, state.unitSystem);
  const equipment = state.manifest?.units ?? [];
  const unit = graph.units.find((u) => u.name === state.selectedUnitId);
  const details = equipment.find((u) => u.name === state.selectedUnitId);
  const arc = graph.arcs.find((a) => a.name === state.selectedArcId);
  const duties = equipment.flatMap((u) => u.energy ?? []);
  const energy = duties.find((e) => e.id === state.selectedEnergyId);
  const diagnostics =
    model === state.projection
      ? (state.diagnostics ?? model?.diagnostics)
      : model?.diagnostics;
  const locked = !!(
    state.activeJob ||
    state.paretoPreviewSnapshot ||
    state.staleWhileRunning ||
    model?.rev !== state.rev
  );
  return {
    model,
    diagnostics,
    graph,
    unit,
    details,
    arc,
    duties,
    energy,
    locked,
    equipment,
    system: state.unitSystem,
  };
}
