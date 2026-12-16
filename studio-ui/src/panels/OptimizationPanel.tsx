import { qualified, label, measurement } from "../utils/engineeringFormat";
import { useState } from "react";
import { create } from "zustand";
import { api } from "../api/http";
import type {
  AddInequalityOp,
  SetObjectiveOp,
  JsonValue,
  SolveRunRecord,
} from "../api/contracts";
import {
  showError,
  useStudioStore,
  visibleProjection,
} from "../state/studioStore";
import ParetoChart from "./ParetoChart";
import { Binding, Dual } from "./EquationInspector";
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
export default function OptimizationPanel() {
  const model = useStudioStore(visibleProjection),
    { projection, activeJob, paretoPreviewSnapshot, staleWhileRunning } =
      useStudioStore();
  const opt = (model?.topology?.optimization ?? {}) as Optimization;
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
  const inequalities =
    model?.equations?.filter((e) => (e.lb ?? null) !== (e.ub ?? null)) ?? [];
  return (
    <div className="sp">
      <h3>Objective</h3>
      <strong>
        {opt.objective && label(opt.objective.sense ?? "")}{" "}
        {opt.objective && qualified(opt.objective.target ?? "")}
      </strong>
      {Object.entries(model?.topology?.kpis ?? {}).map(([key, value]) => (
        <div key={key}>
          {label(key)} · {String(value)}
        </div>
      ))}
      {!opt.objective &&
        !Object.keys(model?.topology?.kpis ?? {}).length &&
        "No objective reported"}
      {(opt.illustrative ||
        opt.objective?.illustrative ||
        opt.objective?.target === "ECON.profit_millions") && (
        <p className="uc">Illustrative economics only</p>
      )}
      <h3>Decision bounds</h3>
      {opt.decisions?.map((name) => {
        const v = model?.variables?.find(
          (v) => v.name === name || v.name === "fs." + name,
        );
        if (!v) return <p key={name}>{qualified(name)} · Bounds unavailable</p>;
        return (
          <div className="entry" key={name}>
            {qualified(name)}
            <p>
              {v.lb == null ? "−∞" : measurement(v.lb, v.units)} ≤{" "}
              {measurement(v.value, v.units)} ≤{" "}
              {v.ub == null ? "∞" : measurement(v.ub, v.units)}
            </p>
          </div>
        );
      })}
      <h3>Inequalities</h3>
      {!opt.inequalities?.length && !inequalities.length && (
        <p>No inequality constraints</p>
      )}
      {opt.inequalities?.map((c) => (
        <div key={c.name}>
          {label(c.name)} · {qualified(c.target)} {c.sense}{" "}
          {measurement(c.value, c.units)}
        </div>
      ))}
      {inequalities.map((e) => (
        <div className="entry" key={e.name}>
          {qualified(e.name)} · [{e.lb ?? "−∞"}, {e.ub ?? "∞"}]{" "}
          <Binding equation={e} model={model} /> <Dual {...e} />
        </div>
      ))}
      <h3>Pareto sweep</h3>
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
          <h3>
            {run.status} · rev {run.rev}
          </h3>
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
