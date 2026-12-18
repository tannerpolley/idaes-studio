import type { DynamicSpec, Q, Target } from "../../api/dynamics";
import { formatUnitName, label } from "../../utils/engineeringFormat";
import { edit } from "./model";

export function targetName(t: Target) {
  return [formatUnitName(t.unit), label(t.variable), t.component]
    .filter(Boolean)
    .join(" · ");
}

export function TrialEditor({
  spec,
  units,
}: {
  spec: DynamicSpec;
  units: string[];
}) {
  const draft = structuredClone(spec);
  function save() {
    edit({ trial: draft });
  }
  function number(name: string, value: number, set: (v: number) => void) {
    return (
      <label>
        {name}
        <input
          required
          type="number"
          step="any"
          value={Number.isNaN(value) ? "" : value}
          onChange={(e) => {
            set(e.target.valueAsNumber);
            save();
          }}
        />
      </label>
    );
  }
  function choice<T extends string>(
    name: string,
    value: T,
    options: readonly T[],
    set: (v: T) => void,
    format: (v: T) => string = (v) => v,
  ) {
    return (
      <label>
        {name}
        <select
          value={value}
          onChange={(e) => {
            set(e.target.value as T);
            save();
          }}
        >
          {options.map((v) => (
            <option key={v} value={v}>
              {format(v)}
            </option>
          ))}
        </select>
      </label>
    );
  }
  function quantity(name: string, q: Q) {
    return (
      <div className="dy-fields">
        {number(name, q.value, (v) => (q.value = v))}
        <label>
          Units
          <input
            required
            aria-label={name + " units"}
            value={q.units}
            onChange={(e) => {
              q.units = e.target.value;
              save();
            }}
          />
        </label>
      </div>
    );
  }
  const grid = draft.discretization;
  const time = draft.time_units;
  return (
    <>
      <h3>Time horizon</h3>
      <div className="dy-fields">
        {number(
          "Start",
          draft.t_start,
          (v) => (draft.initial_time = draft.t_start = v),
        )}
        {number("End", draft.t_end, (v) => (draft.t_end = v))}
        {choice(
          "Time units",
          time,
          ["s", "min", "h"],
          (v) => (draft.time_units = v),
        )}
      </div>
      {choice(
        "Discretization",
        grid.method,
        ["dae.finite_difference", "dae.collocation"],
        (method) =>
          (draft.discretization =
            method === "dae.collocation"
              ? { method, scheme: "LAGRANGE-RADAU", ncp: 3, nfe: grid.nfe }
              : { method, scheme: "BACKWARD", nfe: grid.nfe }),
        (v) =>
          v === "dae.collocation"
            ? "Collocation · Lagrange–Radau"
            : "Finite difference · Backward",
      )}
      <div className="dy-fields">
        {number("Elements", grid.nfe, (v) => (grid.nfe = v))}
        {grid.method === "dae.collocation" &&
          number("Collocation points", grid.ncp, (v) => (grid.ncp = v))}
      </div>
      {draft.holdups.map((h, i) => (
        <section key={i}>
          <h3>Vessel holdup {i + 1}</h3>
          <div className="dy-fields">
            {choice(
              "Equipment",
              h.unit,
              units.includes(h.unit) ? units : [h.unit, ...units],
              (v) => (h.unit = v),
              formatUnitName,
            )}
            <label>
              Phase
              <input
                required
                value={h.phase}
                onChange={(e) => {
                  h.phase = e.target.value;
                  save();
                }}
              />
            </label>
          </div>
          {quantity("Volume", h.volume)}
        </section>
      ))}
      {draft.disturbances.map((d, i) => (
        <section key={i}>
          <h3>Disturbance {i + 1}</h3>
          {targetName(d.target)}
          {choice(
            "Profile",
            d.type,
            ["step", "ramp"],
            (type) => {
              const { target, start, change } = d;
              draft.disturbances[i] =
                type === "step"
                  ? { type, target, start, change }
                  : { type, target, start, change, end: draft.t_end };
            },
            (v) => (v === "step" ? "Step" : "Ramp"),
          )}
          <div className="dy-fields">
            {number(
              "Event start (" + time + ")",
              d.start,
              (v) => (d.start = v),
            )}
            {d.type === "ramp" &&
              number("Ramp end (" + time + ")", d.end, (v) => (d.end = v))}
          </div>
          {quantity("Change", d.change)}
        </section>
      ))}
      {draft.controllers.map((c, i) => (
        <section key={i}>
          <h3>Controller {i + 1}</h3>
          <div>CV · {targetName(c.cv)}</div>
          <div>MV · {targetName(c.mv)}</div>
          {choice(
            "Control mode",
            c.controller_type,
            ["P", "PI", "PID"],
            (mode) => {
              c.controller_type = mode;
              if (mode === "P") {
                delete c.gain_i;
                delete c.gain_b;
                c.antiwindup = "NONE";
              } else
                c.gain_i ??= {
                  value: 0,
                  units: "(" + c.gain_p.units + ")/" + time,
                };
              if (mode !== "PID") delete c.gain_d;
              else
                c.gain_d ??= {
                  value: 0,
                  units: "(" + c.gain_p.units + ")*" + time,
                };
            },
          )}
          {quantity("Setpoint", c.setpoint)}
          {quantity("Proportional gain", c.gain_p)}
          {c.gain_i && quantity("Integral gain", c.gain_i)}
          {c.gain_d && quantity("Derivative gain", c.gain_d)}
          <button
            type="button"
            aria-pressed={!!c.mv_bounds}
            onClick={() => {
              if (c.mv_bounds) {
                delete c.mv_bounds;
                delete c.gain_b;
                c.antiwindup = "NONE";
              } else c.mv_bounds = { lower: NaN, upper: NaN, units: "" };
              save();
            }}
          >
            {c.mv_bounds ? "Remove" : "Add"} output bounds
          </button>
          {c.mv_bounds && (
            <>
              <div className="dy-fields">
                {number(
                  "Lower",
                  c.mv_bounds.lower,
                  (v) => (c.mv_bounds!.lower = v),
                )}
                {number(
                  "Upper",
                  c.mv_bounds.upper,
                  (v) => (c.mv_bounds!.upper = v),
                )}
              </div>
              <label>
                Bound units
                <input
                  required
                  value={c.mv_bounds.units}
                  onChange={(e) => {
                    c.mv_bounds!.units = e.target.value;
                    save();
                  }}
                />
              </label>
              {c.controller_type !== "P" &&
                choice(
                  "Anti-windup",
                  c.antiwindup,
                  ["NONE", "CONDITIONAL_INTEGRATION", "BACK_CALCULATION"],
                  (v) => {
                    c.antiwindup = v;
                    if (v === "BACK_CALCULATION")
                      c.gain_b = { value: 0, units: time + "**-1" };
                    else delete c.gain_b;
                  },
                  (v) =>
                    ({
                      NONE: "None",
                      CONDITIONAL_INTEGRATION: "Conditional integration",
                      BACK_CALCULATION: "Back calculation",
                    })[v],
                )}
              {c.gain_b && quantity("Back calculation gain", c.gain_b)}
            </>
          )}
        </section>
      ))}
    </>
  );
}
