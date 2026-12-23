import { useState } from "react";
import type { VariableInfo, FlowsheetOp } from "../api/contracts";
import { showEquation } from "../state/commands";
import { focusUnit } from "../state/navigation";
import {
  patch,
  showError,
  useStudioStore,
  visibleProjection,
  type UnitSystem,
} from "../state/studioStore";
import {
  displayUnit,
  formatUnitName,
  measurement,
  qualified,
  unitName,
} from "../utils/engineeringFormat";
import { fixedLimitViolation } from "../utils/limitWarnings";
import { valueSystem } from "../utils/specs";
import {
  Dual,
  extra,
  useInspection,
  useInspectionKey,
} from "./EquationInspector";
import { SourceLink } from "./ProjectFilesPanel";

function VariableValue({
  value,
  units,
  system,
}: {
  value: number | null | undefined;
  units?: string | null;
  system: UnitSystem;
}) {
  if (value == null) return <span className="var-value">—</span>;
  const primary = measurement(value, units, system);
  const base = unitName(units);
  const shown = displayUnit(units, system);
  if (base === "—" || shown === base) {
    return <span className="var-value">{primary}</span>;
  }
  return (
    <span className="var-value">
      {`${primary} · ${Number(value.toPrecision(5))} ${base}`}
    </span>
  );
}

export default function VariableInspector() {
  return <Page key={useInspectionKey("variables")} />;
}
function Page() {
  const { controls, paths, focus, data, variables } =
    useInspection("variables");
  const unitSystem = useStudioStore((s) => s.unitSystem);
  const manifest = useStudioStore((s) => s.manifest);
  const model = useStudioStore(visibleProjection);
  const locked = useStudioStore(
    (s) =>
      !!(
        s.activeJob ||
        s.staleWhileRunning ||
        s.paretoPreviewSnapshot ||
        s.rev !== data?.rev
      ),
  );
  const [busy, save] = useState(false);
  async function apply(op: FlowsheetOp) {
    save(true);
    try {
      await patch(op);
    } catch (e) {
      showError(e);
    } finally {
      save(false);
    }
  }
  return (
    <div className="sp inspection">
      {controls}
      {variables.map((v) => {
        const dual = extra(data ?? null, "variable_duals", v.name);
        const system = valueSystem(
          v.name,
          v.units,
          unitSystem,
          manifest,
          model,
        );
        const status = v.fixed ? "Specified" : "Calculated";
        const violation = v.fixed
          ? fixedLimitViolation(v.value, v.lb, v.ub)
          : null;
        const bound = violation
          ? violation.side === "above"
            ? "Above upper limit"
            : "Below lower limit"
          : v.active_bound === "both"
            ? "At both limits"
            : v.active_bound === "lb"
              ? "At lower limit"
              : v.active_bound === "ub"
                ? "At upper limit"
                : null;
        return (
          <details
            key={v.name}
            className={"entry" + (focus === v.name ? " focused" : "")}
            open={focus === v.name}
          >
            <summary>
              <strong>{paths ? v.name : qualified(v.name)}</strong>{" "}
              <VariableValue
                value={v.value}
                units={v.units}
                system={system}
              />{" "}
              <span className="inspection-status">{bound ?? status}</span>
            </summary>
            {paths && <SourceLink {...v} />}
            <dl>
              <dt>Value</dt>
              <dd>
                <VariableValue
                  value={v.value}
                  units={v.units}
                  system={system}
                />
              </dd>
              <dt>Lower limit</dt>
              <dd>
                {v.lb == null ? (
                  "−∞"
                ) : (
                  <VariableValue
                    value={v.lb}
                    units={v.units}
                    system={system}
                  />
                )}
              </dd>
              <dt>Upper limit</dt>
              <dd>
                {v.ub == null ? (
                  "∞"
                ) : (
                  <VariableValue
                    value={v.ub}
                    units={v.units}
                    system={system}
                  />
                )}
              </dd>
              <dt>Scale factor</dt>
              <dd>{measurement(v.scaling_factor)}</dd>
              <dt>Status</dt>
              <dd>
                {status}
                {bound && " · " + bound}
              </dd>
              <dt>Owning equipment</dt>
              <dd>
                {v.unit ? (
                  <button
                    type="button"
                    onClick={() => focusUnit(v.unit!)}
                  >
                    {formatUnitName(v.unit)}
                  </button>
                ) : (
                  "—"
                )}
              </dd>
            </dl>
            <Dual
              dual={typeof dual === "number" ? dual : null}
              units={v.units}
            />
            <Actions
              key={JSON.stringify([v.value, v.lb, v.ub, v.scaling_factor])}
              variable={v}
              disabled={locked || busy}
              apply={apply}
            />
            {v.equations && (
              <>
                <h3>
                  Used in {v.equations.length}{" "}
                  {v.equations.length === 1 ? "equation" : "equations"}
                </h3>
                <div className="inspection-links">
                  {v.equations.map((name) => (
                    <button
                      type="button"
                      key={name}
                      onClick={() => showEquation(name)}
                    >
                      {paths ? name : qualified(name)}
                    </button>
                  ))}
                </div>
              </>
            )}
          </details>
        );
      })}
    </div>
  );
}

function Actions({
  variable: v,
  disabled,
  apply,
}: {
  variable: VariableInfo;
  disabled: boolean;
  apply: (op: FlowsheetOp) => void;
}) {
  const { name: target, units } = v;
  const [value, setValue] = useState(String(v.value ?? ""));
  const [lower, setLower] = useState(String(v.lb ?? ""));
  const [upper, setUpper] = useState(String(v.ub ?? ""));
  const [scale, setScale] = useState(String(v.scaling_factor ?? ""));
  const lb = lower === "" ? null : Number(lower),
    ub = upper === "" ? null : Number(upper);
  return (
    <fieldset disabled={disabled}>
      <legend>Adjust in model units · {unitName(units)}</legend>
      <div className="line">
        <label>
          Value
          <input
            type="number"
            step="any"
            value={value}
            onChange={(e) => setValue(e.target.value)}
          />
        </label>
        <button
          type="button"
          disabled={!value || !Number.isFinite(+value)}
          onClick={() =>
            apply({ op: "set_spec", target, value: +value, fixed: true })
          }
        >
          Specify Value
        </button>
        <button
          type="button"
          onClick={() => apply({ op: "unfix_spec", target })}
        >
          Release to Calculated
        </button>
      </div>
      <form
        className="line"
        onSubmit={(e) => {
          e.preventDefault();
          apply({ op: "set_bounds", target, lb, ub });
        }}
      >
        <label>
          Lower limit
          <input
            type="number"
            step="any"
            value={lower}
            onChange={(e) => setLower(e.target.value)}
          />
        </label>
        <label>
          Upper limit
          <input
            type="number"
            step="any"
            value={upper}
            onChange={(e) => setUpper(e.target.value)}
          />
        </label>
        <button disabled={lb != null && ub != null && lb > ub} type="submit">
          Apply Limits
        </button>
      </form>
      <div className="line">
        <label>
          Scale factor
          <input
            type="number"
            step="any"
            value={scale}
            onChange={(e) => setScale(e.target.value)}
          />
        </label>
        <button
          type="button"
          disabled={!(+scale > 0 && Number.isFinite(+scale))}
          onClick={() => apply({ op: "scale_spec", target, factor: +scale })}
        >
          Apply Scale
        </button>
      </div>
    </fieldset>
  );
}
