import { showVariable } from "../state/commands";
import "./equations.css";
import {
  qualified,
  unitName,
  formatUnitName,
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
  setStudio,
  isStale,
} from "../state/studioStore";
import { SourceLink } from "./ProjectFilesPanel";

/** Pass `objective`, the objective's unit or null when undeclared, to name it. */
export function Dual({
  dual,
  units,
  objective,
}: {
  dual?: number | null;
  units?: string | null;
  objective?: string | null;
}) {
  if (dual == null) return null;
  const unit = units ? unitName(units) : "constraint unit";
  const basis =
    objective !== undefined
      ? `${objective ?? "objective"} per ${unit === "—" ? "unit" : unit}`
      : units
        ? "objective / (" + unit + ")"
        : "objective / constraint unit";
  return (
    <span className="dual" title={`${dual} ${basis}`}>
      Shadow Price {Number(dual.toPrecision(4))} {basis}
    </span>
  );
}
function expression(e: EquationInfo, paths: boolean) {
  if (!paths && /(?:fs|idaes)\./.test(e.latex ?? ""))
    return <p>Show technical paths to view this expression.</p>;
  if (e.latex_truncated)
    return paths ? (
      <p>{e.latex?.replace(/^\\text\{(.*)\}$/, "$1")}</p>
    ) : (
      <p>
        Equation too long to display. Turn on Show technical paths to see it.
      </p>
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
      <p>Equation cannot be displayed.</p>
    );
  }
}
const limit = 15;
export function extra(
  model: ModelProjection | null,
  key: string,
  name: string,
) {
  const map = model?.topology?.[key];
  return map && typeof map === "object" && !Array.isArray(map)
    ? map[name]
    : null;
}
export function atBound(equation: EquationInfo, body: number) {
  // Match the model adapter's active-bound tolerances.
  return [equation.lb, equation.ub].some(
    (b) =>
      b != null &&
      Math.abs(body - b) <=
        Math.max(1e-8, 1e-9 * Math.max(Math.abs(body), Math.abs(b))),
  );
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
  return atBound(equation, body) ? (
    <span className="dual">Active bound</span>
  ) : null;
}
type Target = "variables" | "equations";
const statuses = ["All", "Specified", "Calculated", "At a Limit"] as const;

export function useInspection(target: Target) {
  const unit = useStudioStore((s) => s.selectedUnitId);
  const stale = useStudioStore(isStale);
  const focus = useStudioStore((s) =>
    target === "variables" ? s.variableFocus : s.equationFocus,
  );
  const model = useStudioStore(visibleProjection);
  const cached = useStudioStore((s) =>
    Boolean(s.paretoPreviewSnapshot || s.activeJob || s.staleWhileRunning),
  );
  const [paths, toggle] = useState(false);
  const [query, search] = useState("");
  const [sort, order] = useState(false);
  const [status, choose] = useState<(typeof statuses)[number]>("All");
  const [offset, move] = useState(0);
  const [result, set] = useState<InspectModelOutput>();
  useEffect(() => {
    set(undefined);
  }, [target, cached, focus, unit, query, sort, status, offset]);
  const rev = model?.rev;
  const stateSeq = model?.state_seq;
  useEffect(() => {
    if (rev == null || cached) return;
    let current = true;
    api
      .inspect({
        target,
        detail_level: "full",
        filters: focus
          ? { names: [focus] }
          : {
              ...(unit && { unit }),
              ...(query && { query }),
              ...(sort && { sort: "residual" }),
              ...(status === "At a Limit"
                ? { at_bound: true }
                : status !== "All"
                  ? { fixed: status === "Specified" }
                  : {}),
            },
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
  }, [target, rev, stateSeq, cached, focus, unit, query, sort, status, offset]);
  const data = cached ? model : result?.projection;
  function matches({ name }: { name: string }) {
    return focus
      ? name === focus
      : (!unit || name.startsWith("fs." + unit + ".")) &&
          name.toLowerCase().includes(query.toLowerCase());
  }
  let equations = data?.equations ?? [],
    variables = data?.variables ?? [];
  if (cached) {
    equations = equations.filter(matches);
    if (sort)
      equations.sort(
        (a, b) =>
          Math.abs(b.residual ?? 0) - Math.abs(a.residual ?? 0) ||
          Number(a.residual == null) - Number(b.residual == null),
      );
    variables = variables.filter(
      (v) =>
        matches(v) &&
        (focus ||
          status === "All" ||
          (status === "At a Limit"
            ? !!v.active_bound
            : v.fixed === (status === "Specified"))),
    );
  }
  const total = cached
    ? (target === "variables" ? variables : equations).length
    : (result?.total ?? 0);
  const controls = (
    <div className="inspection-controls">
      {stale && (
        <div className="stale-notice" role="status">
          Results out of date — edited since last solve
        </div>
      )}
      {focus ? (
        <button
          type="button"
          onClick={() =>
            setStudio(
              target === "variables"
                ? { variableFocus: null }
                : { equationFocus: null },
            )
          }
        >
          Show All
        </button>
      ) : (
        <>
          {unit && <strong>{formatUnitName(unit)}</strong>}
          <input
            type="search"
            aria-label={"Search " + target}
            placeholder={"Search " + target}
            value={query}
            onChange={(e) => {
              search(e.target.value);
              move(0);
            }}
          />
          {target === "variables" ? (
            <div className="inspection-options">
              {statuses.map((s) => (
                <button
                  type="button"
                  key={s}
                  aria-pressed={status === s}
                  onClick={() => {
                    choose(s);
                    move(0);
                  }}
                >
                  {s}
                </button>
              ))}
            </div>
          ) : (
            <label>
              <input
                type="checkbox"
                checked={sort}
                onChange={(e) => {
                  order(e.target.checked);
                  move(0);
                }}
              />{" "}
              Largest Residuals First
            </label>
          )}
          <div className="line">
            <button
              type="button"
              disabled={!offset}
              onClick={() => move(offset - limit)}
            >
              Previous
            </button>
            {total ? offset + 1 : 0}–{Math.min(offset + limit, total)} of{" "}
            {total}
            <button
              type="button"
              disabled={offset + limit >= total}
              onClick={() => move(offset + limit)}
            >
              Next
            </button>
          </div>
        </>
      )}
      <label>
        <input
          type="checkbox"
          checked={paths}
          onChange={(e) => toggle(e.target.checked)}
        />{" "}
        Show technical paths
      </label>
      {data && !total && <p>No matching {target}</p>}
    </div>
  );
  return {
    controls,
    paths,
    focus,
    data,
    equations: cached ? equations.slice(offset, offset + limit) : equations,
    variables: cached ? variables.slice(offset, offset + limit) : variables,
  };
}

export function useInspectionKey(target: Target) {
  return useStudioStore((s) =>
    JSON.stringify([
      s.selectedUnitId,
      target === "variables" ? s.variableFocus : s.equationFocus,
    ]),
  );
}
export default function EquationInspector() {
  return <Page key={useInspectionKey("equations")} />;
}
function Page() {
  const { controls, paths, focus, data, equations } =
    useInspection("equations");
  return (
    <div className="sp inspection">
      {controls}
      {equations.map((e) => {
        const body = extra(data ?? null, "equation_bodies", e.name);
        return (
          <details
            key={e.name}
            className={"entry" + (focus === e.name ? " focused" : "")}
            open
          >
            <summary>
              <strong>{paths ? e.name : qualified(e.name)}</strong>{" "}
              {!e.active && "Inactive"}{" "}
              <span className="eq-residual">
                Residual{" "}
                {e.residual == null
                  ? "—"
                  : Math.abs(e.residual).toExponential(3)}{" "}
                {unitName(e.units)}
              </span>
            </summary>
            {paths && <SourceLink {...e} />}
            {expression(e, paths)}
            {paths && (!e.latex || e.latex_truncated) && body != null && (
              <code>Body {String(body)}</code>
            )}
            <Binding equation={e} model={data ?? null} /> <Dual {...e} />
            <VariableChips names={e.variables ?? []} paths={paths} />
          </details>
        );
      })}
    </div>
  );
}
function VariableChips({ names, paths }: { names: string[]; paths: boolean }) {
  const [all, expand] = useState(false);
  return (
    <div className="inspection-links">
      {(all ? names : names.slice(0, 12)).map((name) => (
        <button type="button" key={name} onClick={() => showVariable(name)}>
          {paths ? name : qualified(name)}
        </button>
      ))}
      {!all && names.length > 12 && (
        <button type="button" onClick={() => expand(true)}>
          +{names.length - 12} more
        </button>
      )}
    </div>
  );
}
