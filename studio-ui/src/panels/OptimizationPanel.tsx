import {
  qualified,
  label,
  measurement,
  unitName,
} from "../utils/engineeringFormat";
import { useState } from "react";
import { create } from "zustand";
import { api } from "../api/http";
import type {
  AddInequalityOp,
  EquationInfo,
  ModelProjection,
  SetObjectiveOp,
  JsonValue,
  SolveRunRecord,
} from "../api/contracts";
import {
  showError,
  useStudioStore,
  valuesLabel,
  visibleProjection,
} from "../state/studioStore";
import ParetoChart from "./ParetoChart";
import { atBound, Binding, Dual, extra } from "./EquationInspector";
import { ResultsNotice } from "./workspace/ResultsNotice";
type Optimization = {
  objective?: SetObjectiveOp & { illustrative?: boolean };
  illustrative?: boolean;
  decisions?: string[];
  inequalities?: AddInequalityOp[];
  studies?: Record<string, JsonValue>[];
};
const useSweep = create<{ busy: boolean; run?: SolveRunRecord }>(() => ({
  busy: false,
}));
type Model = { model: ModelProjection | null };
const optimization = (model: ModelProjection | null) =>
  (model?.topology?.optimization ?? {}) as Optimization;
const rounded = (value: number) => Number(value.toPrecision(6));

/** The unit of a reported objective, or null when the model declares none. */
function objectiveUnit(model: ModelProjection | null, key: string) {
  const unit = extra(model, "kpi_units", key);
  if (typeof unit !== "string") return null;
  // Labels such as "million USD/year" are words, not a Pyomo unit expression.
  return unit.includes(" ") ? unit : unitName(unit);
}

/** The objective with its value, unit and result status. */
export function ObjectiveDisplay({ model }: Model) {
  const state = useStudioStore(valuesLabel);
  const opt = optimization(model);
  const kpis = Object.entries(model?.topology?.kpis ?? {});
  return (
    <>
      <strong>
        {opt.objective && label(opt.objective.sense ?? "")}{" "}
        {opt.objective && qualified(opt.objective.target ?? "")}
      </strong>
      {kpis.map(([key, value]) => {
        const unit = objectiveUnit(model, key);
        return (
          <div key={key}>
            {label(key)} ·{" "}
            {typeof value === "number" ? (
              <span title={`${value} ${unit ?? "(unit not declared)"}`}>
                {rounded(value)} {unit ?? "· unit not declared"}
              </span>
            ) : (
              "—"
            )}{" "}
            {state && <span className="tag uc">{state}</span>}
          </div>
        );
      })}
      {!opt.objective && !kpis.length && "No objective reported"}
      {(opt.illustrative ||
        opt.objective?.illustrative ||
        opt.objective?.target === "ECON.profit_millions") && (
        <p className="uc">Illustrative economics only</p>
      )}
    </>
  );
}

/** Distinguish clear misses from slack and values close to either limit. */
function limitReading(e: EquationInfo, model: ModelProjection | null) {
  if (!e.active) return { status: "inactive" };
  const body = extra(model, "equation_bodies", e.name);
  if (typeof body !== "number" || !Number.isFinite(body))
    return { status: "unknown" };
  if (atBound(e, body)) return { status: "bound" };
  const tolerance = (limit: number) =>
    Math.max(1e-8, 1e-6 * Math.max(Math.abs(body), Math.abs(limit)));
  const lower = e.lb == null ? Infinity : (body - e.lb) / tolerance(e.lb);
  const upper = e.ub == null ? Infinity : (e.ub - body) / tolerance(e.ub);
  const gap = Math.min(lower, upper);
  if (gap < -1) return { status: "missed", body };
  return { status: gap > 1 ? "inactive" : "near" };
}

/**
 * Inequality limits with their shadow prices, both in the model's own units.
 * `activeOnly` uses the same active bounds as the equation inspector.
 */
export function LimitsDisplay({
  model,
  activeOnly,
}: Model & { activeOnly?: boolean }) {
  const state = useStudioStore(valuesLabel);
  const saved = optimization(model).inequalities ?? [];
  const kpis = Object.keys(model?.topology?.kpis ?? {});
  const objective = kpis.length === 1 ? objectiveUnit(model, kpis[0]) : null;
  const rows = (model?.equations ?? [])
    .filter((e) => (e.lb ?? null) !== (e.ub ?? null))
    .map((e) => ({ e, reading: limitReading(e, model) }))
    .filter(({ reading }) => !activeOnly || reading.status === "bound");
  // A simulation does not contain the saved limits, so show them as entered.
  const absent = activeOnly
    ? []
    : saved.filter(
        (c) => !model?.equations?.some((e) => e.name === "fs." + c.name),
      );
  if (!rows.length && !absent.length)
    return (
      <p>{activeOnly ? "No active limits" : "No inequality constraints"}</p>
    );
  return (
    <>
      {absent.map((c) => (
        <div key={c.name}>
          {label(c.name)} · {qualified(c.target)} {c.sense}{" "}
          {measurement(c.value, c.units)}
        </div>
      ))}
      {rows.some(({ e }) => e.dual != null) &&
        (state ? (
          <p>
            Shadow prices <span className="tag uc">{state}</span>
          </p>
        ) : (
          <p>
            Shadow price: approximate change in the objective when the limit
            rises by one unit, near this solution.
          </p>
        ))}
      {rows.map(({ e, reading }) => {
        const target = saved.find((c) => "fs." + c.name === e.name)?.target;
        const unit = unitName(e.units);
        return (
          <div className="entry" key={e.name}>
            {qualified(e.name)} {target && "· " + qualified(target) + " "}
            <span title={`[${e.lb ?? "−∞"}, ${e.ub ?? "∞"}]`}>
              [{e.lb == null ? "−∞" : rounded(e.lb)},{" "}
              {e.ub == null ? "∞" : rounded(e.ub)}]
              {unit === "—" ? "" : " " + unit}
            </span>{" "}
            <Binding equation={e} model={model} />
            {reading.status === "inactive" && <small>· Not active</small>}
            {reading.status === "near" && <small>· Near limit</small>}
            {reading.status === "unknown" && <small>· Value unavailable</small>}
            {reading.status === "missed" && reading.body != null && (
              <small title={String(reading.body)}>
                Not met · now {rounded(reading.body)}
                {unit === "—" ? "" : " " + unit}
              </small>
            )}{" "}
            <Dual {...e} objective={objective} />
          </div>
        );
      })}
    </>
  );
}

const unresolved: Record<string, string> = {
  missing: "Not in the current model",
  ambiguous: "Matches more than one variable",
  not_variable: "Not a variable",
};
function Decision({ model, name }: Model & { name: string }) {
  const target = extra(model, "decision_targets", name) as {
    name?: string;
    reason?: string;
  } | null;
  const v = model?.variables?.find((v) => v.name === target?.name);
  if (!v)
    return (
      <p>
        {qualified(name)} ·{" "}
        {unresolved[target?.reason ?? ""] ?? "Bounds unavailable"}
      </p>
    );
  return (
    <div className="entry">
      {qualified(name)}
      <p>
        {v.lb == null ? "−∞" : measurement(v.lb, v.units)} ≤{" "}
        {measurement(v.value, v.units)} ≤{" "}
        {v.ub == null ? "∞" : measurement(v.ub, v.units)}
      </p>
    </div>
  );
}

export default function OptimizationPanel() {
  const model = useStudioStore(visibleProjection),
    { projection, activeJob, paretoPreviewSnapshot, staleWhileRunning } =
      useStudioStore();
  const opt = optimization(model);
  const { busy, run } = useSweep();
  const [index, pick] = useState(0),
    [constraint, set] = useState(""),
    [values, edit] = useState("");
  const study = opt.studies?.[index],
    numbers = values.split(",").map((s) => (s.trim() ? Number(s) : NaN));
  async function sweep() {
    useSweep.setState({ busy: true });
    try {
      const result = await api.solve({
        mode: "optimize",
        wait: true,
        sweep: study ?? { constraint, values: numbers, warm_start: true },
      });
      if (result.run) useSweep.setState({ run: result.run });
      if (result.error) showError(result.error.message);
      else if (!result.run)
        showError("No sweep results returned · " + result.status);
    } catch (e) {
      showError(e);
    } finally {
      useSweep.setState({ busy: false });
    }
  }
  return (
    <div className="sp">
      <ResultsNotice />
      <h3>Objective</h3>
      <ObjectiveDisplay model={model} />
      <h3>Decision bounds</h3>
      {opt.decisions?.map((name) => (
        <Decision key={name} model={model} name={name} />
      ))}
      <h3>Inequalities</h3>
      <LimitsDisplay model={model} />
      <h3>Trade-off Curve (Pareto)</h3>
      {study ? (
        <select
          aria-label="Study"
          value={index}
          onChange={(e) => pick(+e.target.value)}
        >
          {opt.studies?.map((s, i) => (
            <option key={i} value={i}>
              {label(String(s.name ?? s.constraint))}
            </option>
          ))}
        </select>
      ) : (
        <>
          <label>
            Constraint
            {opt.inequalities?.length ? (
              <select value={constraint} onChange={(e) => set(e.target.value)}>
                <option value="">Choose a constraint</option>
                {opt.inequalities.map((c) => (
                  <option key={c.name} value={c.name}>
                    {label(c.name)}
                  </option>
                ))}
              </select>
            ) : (
              <input value={constraint} onChange={(e) => set(e.target.value)} />
            )}
          </label>
          <label>
            ε values, comma separated
            <input value={values} onChange={(e) => edit(e.target.value)} />
          </label>
        </>
      )}
      <button
        disabled={
          busy ||
          !!activeJob ||
          !!paretoPreviewSnapshot ||
          staleWhileRunning ||
          (!study && (!constraint || !numbers.every(Number.isFinite)))
        }
        onClick={sweep}
      >
        {busy ? "Running…" : "Run sweep"}
      </button>
      {run && (
        <>
          <h3>{label(run.status)}</h3>
          <ParetoChart points={run.pareto ?? []} />
        </>
      )}
      {!run && projection?.topology?.pareto && (
        <ParetoChart
          points={
            projection.topology.pareto as unknown as NonNullable<
              SolveRunRecord["pareto"]
            >
          }
        />
      )}
    </div>
  );
}
