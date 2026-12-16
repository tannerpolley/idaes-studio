import {
  label,
  qualified,
  unitName,
  measurement,
} from "../utils/engineeringFormat";
import { useEffect, useState } from "react";
import katex from "katex";
import "katex/dist/katex.min.css";
import type {
  EquationInfo,
  InspectModelOutput,
  ModelProjection,
} from "../api/contracts";
import { api } from "../api/http";
import {
  useStudioStore,
  visibleProjection,
  showError,
} from "../state/studioStore";
import { SourceLink } from "./ProjectFilesPanel";

export function Dual({
  dual,
  units,
}: {
  dual?: number | null;
  units?: string | null;
}) {
  return dual == null ? null : (
    <span className="dual">
      Shadow Price {Number(dual.toPrecision(4))}{" "}
      {units
        ? "objective / (" + unitName(units) + ")"
        : "objective / constraint unit"}
    </span>
  );
}
function expression(e: EquationInfo, paths: boolean) {
  if (!paths && /(?:fs|idaes)\./.test(e.latex ?? ""))
    return <p>Show technical paths to view this expression.</p>;
  if (e.latex_truncated)
    return (
      <p>Expression truncated · {e.latex?.replace(/^\\text\{(.*)\}$/, "$1")}</p>
    );
  if (!e.latex) return null;
  try {
    return (
      <div
        className="scroll"
        dangerouslySetInnerHTML={{
          __html: katex.renderToString(e.latex, {
            maxExpand: 500,
            maxSize: 20,
          }),
        }}
      />
    );
  } catch {
    return paths ? (
      <code>{e.latex}</code>
    ) : (
      <p>Symbolic rendering unavailable</p>
    );
  }
}
const limit = 15;
function extra(model: ModelProjection | null, key: string, name: string) {
  const map = model?.topology?.[key];
  return map && typeof map === "object" && !Array.isArray(map)
    ? map[name]
    : null;
}
export function Binding({
  equation,
  model,
}: {
  equation: EquationInfo;
  model: ModelProjection | null;
}) {
  const body = extra(model, "equation_bodies", equation.name);
  if (
    !equation.active ||
    equation.lb === equation.ub ||
    typeof body !== "number"
  )
    return null;
  // Match the model adapter's active-bound tolerances.
  const atBound = [equation.lb, equation.ub].some(
    (b) =>
      b != null &&
      Math.abs(body - b) <=
        Math.max(1e-8, 1e-9 * Math.max(Math.abs(body), Math.abs(b))),
  );
  return atBound ? <span className="dual">Active bound</span> : null;
}
export default function EquationInspector() {
  const unit = useStudioStore((s) => s.selectedUnitId),
    model = useStudioStore(visibleProjection);
  return <Page key={JSON.stringify([unit, model?.rev, model?.state_seq])} />;
}
function Page() {
  const unit = useStudioStore((s) => s.selectedUnitId),
    model = useStudioStore(visibleProjection),
    preview = useStudioStore((s) => s.paretoPreviewSnapshot);
  const [paths, toggle] = useState(false);
  const [target, choose] = useState<"variables" | "equations">("equations"),
    [offset, move] = useState(0),
    [result, set] = useState<InspectModelOutput>();
  useEffect(() => {
    set(undefined);
    if (!model || preview) return;
    let current = true;
    api
      .inspect({
        target,
        detail_level: "full",
        filters: unit ? { unit } : {},
        offset,
        limit,
      })
      .then((r) => {
        if (current) set(r);
      })
      .catch((e) => {
        if (current) showError(e);
      });
    return () => {
      current = false;
    };
  }, [target, offset, unit, model, preview]);
  const data = result?.projection ?? model;
  const matches = ({ name }: { name: string }) =>
    !unit || name.startsWith("fs." + unit + ".");
  const total = result?.total ?? model?.[target]?.filter(matches).length ?? 0;
  const start = result ? 0 : offset;
  return (
    <div className="sp">
      <label>
        <input
          type="checkbox"
          checked={paths}
          onChange={(e) => toggle(e.target.checked)}
        />
        Show technical paths
      </label>
      <div className="line">
        {(["equations", "variables"] as const).map((t) => (
          <button
            key={label(t)}
            aria-pressed={target === t}
            onClick={() => {
              if (t === target && offset === 0) return;
              set(undefined);
              choose(t);
              move(0);
            }}
          >
            {label(t)}
          </button>
        ))}
      </div>
      <div className="line">
        <button disabled={!offset} onClick={() => move(offset - limit)}>
          Previous
        </button>
        {total ? offset + 1 : 0}–{Math.min(offset + limit, total)} of {total}
        <button
          disabled={offset + limit >= total}
          onClick={() => move(offset + limit)}
        >
          Next
        </button>
      </div>
      {target === "equations"
        ? data?.equations
            ?.filter(matches)
            .slice(start, start + limit)
            .map((e) => {
              const body = extra(data, "equation_bodies", e.name);
              return (
                <div className="entry" key={e.name}>
                  <strong>{paths ? e.name : qualified(e.name)}</strong>{" "}
                  {!e.active && "Inactive"}
                  {paths && <SourceLink {...e} />}
                  {expression(e, paths)}
                  {paths && (!e.latex || e.latex_truncated) && body != null && (
                    <code>Body {String(body)}</code>
                  )}
                  <p>
                    │Residual│{" "}
                    {e.residual == null
                      ? "—"
                      : Math.abs(e.residual).toExponential(3)}{" "}
                    {unitName(e.units)}
                  </p>
                  <Binding equation={e} model={data} /> <Dual {...e} />
                </div>
              );
            })
        : data?.variables
            ?.filter(matches)
            .slice(start, start + limit)
            .map((v) => {
              const dual = extra(data, "variable_duals", v.name);
              return (
                <div className="entry" key={v.name}>
                  <strong>{paths ? v.name : qualified(v.name)}</strong>
                  {paths && <SourceLink {...v} />}
                  <p>
                    {measurement(v.value, v.units)} · [
                    {v.lb == null ? "−∞" : measurement(v.lb, v.units)},{" "}
                    {v.ub == null ? "∞" : measurement(v.ub, v.units)}]{" "}
                    {v.fixed && "fixed"}
                  </p>
                  {v.active_bound && (
                    <span className="dual">
                      Active bound · {v.active_bound}
                    </span>
                  )}{" "}
                  <Dual
                    dual={typeof dual === "number" ? dual : null}
                    units={v.units}
                  />
                </div>
              );
            })}
    </div>
  );
}
