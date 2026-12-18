import { useState } from "react";
import type {
  A,
  CostingSpec,
  Packages,
  Driver,
  Dist,
  Kpi,
  Requests,
  Study,
  Tornado,
  MonteCarlo,
} from "../../api/costing";
import { Num, PickOne, friendly, names, targetLabel, title } from "./common";
import { StudyResults } from "./Results";
const tabs = {
  sensitivity: "Sensitivity",
  tornado: "Tornado",
  "monte-carlo": "Monte Carlo",
};
type Tab = keyof typeof tabs;
type Input = {
  driver: Driver;
  label: string;
  resolve: boolean;
  value: number;
  low: number;
  high: number;
  distribution: Dist;
};
export function options(d: CostingSpec, data: Packages) {
  const list: Input[] = [];
  function add(
    path: string,
    label: string,
    a: Pick<A, "value"> | null | undefined,
    min = 0,
    max = Infinity,
    spec = false,
  ) {
    if (!a || !Number.isFinite(a.value)) return;
    const value = a.value,
      span = Math.abs(value) * 0.1;
    const low = Math.max(min, value - span),
      high = Math.min(max, value + span);
    const resolve =
      spec ||
      (d.package === "watertap" &&
        ["finance.operating_hours", "finance.capacity_factor"].includes(path));
    list.push({
      driver: { kind: spec ? "spec" : "assumption", path },
      label,
      resolve,
      value,
      low,
      high,
      distribution: { kind: "triangular", low, mode: value, high },
    });
  }
  const f = d.finance;
  Object.entries(d.utilities).forEach(([id, u]) =>
    add(
      "utilities." + id + ".rate",
      friendly(id) + " · USD " + d.basis.target_year + "/" + friendly(u.unit),
      u.rate,
    ),
  );
  add("finance.fixed_om_fraction", "Fixed O&M · fraction", f.fixed_om_fraction);
  add(
    "product.sale_price",
    "Sale price · USD " + d.basis.target_year + "/" + friendly(d.product.unit),
    d.product.sale_price,
  );
  add("finance.discount_rate", "WACC · fraction", f.discount_rate);
  add("finance.tax_rate", "Tax · fraction", f.tax_rate, 0, 1 - Number.EPSILON);
  add(
    "finance.working_capital_fraction",
    "Working capital · fraction",
    f.working_capital_fraction,
  );
  add(
    "finance.operating_hours",
    "Operating hours · h/year",
    f.operating_hours,
    0,
    8760,
  );
  add(
    "finance.capacity_factor",
    "Capacity factor · fraction",
    f.capacity_factor,
    0,
    1,
  );
  if (f.installation.kind !== "package")
    add(
      "finance.installation.factor",
      "Installation · ×",
      f.installation.factor,
      1,
    );
  if (d.basis.base_year !== d.basis.target_year)
    add("basis.cepci_target", "Target CEPCI", d.basis.cepci_target);
  data.targets.forEach((t) => {
    if (t.can_sweep && t.fixed && t.value !== null)
      add(
        t.target,
        targetLabel(t),
        { value: t.value },
        -Infinity,
        Infinity,
        true,
      );
  });
  return list;
}
export type StudyRun = { [K in Tab]: { key: K; input: Requests[K] } }[Tab];
export function Studies({
  data,
  draft,
  run,
  result,
  clear,
  disabled,
}: {
  data: Packages;
  draft: CostingSpec;
  run: (r: StudyRun) => void;
  result?: Study | Tornado | MonteCarlo;
  clear: () => void;
  disabled: boolean;
}) {
  const [tab, setTab] = useState<Tab>("sensitivity"),
    [metric, setMetric] = useState<Kpi>("levelized_cost");
  const [samples, setSamples] = useState(1000),
    [bins, setBins] = useState(20),
    [seed, setSeed] = useState(42),
    [points, setPoints] = useState(11);
  const all = options(draft, data);
  const defaults = (key: Tab) => {
    const eligible = all.filter((x) => !x.resolve && x.value > 0);
    return key === "tornado" ? eligible : eligible.slice(0, 1);
  };
  const [inputs, setInputs] = useState(() => defaults(tab));
  const mc = tab === "monte-carlo",
    one = tab === "sensitivity";
  function update(next: Input[]) {
    setInputs(next);
    clear();
  }
  function reset(key: Tab) {
    setTab(key);
    update(defaults(key));
    setSamples(1000);
    setSeed(42);
    setBins(20);
    setPoints(11);
  }
  const solves = one
    ? points
    : mc
      ? samples
      : inputs.filter((i) => i.resolve).length * 2;
  const valid =
    inputs.length > 0 &&
    inputs.every(({ low, high, value, distribution: a }) =>
      mc
        ? a.kind === "normal"
          ? a.std > 0 && Number.isFinite(a.mean)
          : a.low < a.high &&
            (a.kind === "uniform" || (a.low <= a.mode && a.mode <= a.high))
        : low < high && (one || (low <= value && value <= high)),
    ) &&
    (mc
      ? [samples, bins, seed].every(Number.isSafeInteger) &&
        samples > 0 &&
        bins > 0 &&
        seed >= 0
      : !one || (Number.isSafeInteger(points) && points >= 2));
  function launch() {
    const base = { metric, costing: draft, expected_rev: data.rev };
    if (one) {
      const { driver, low, high } = inputs[0];
      run({
        key: "sensitivity",
        input: {
          ...base,
          driver,
          values: Array.from({ length: points }, (_, i) =>
            i === points - 1 ? high : low + ((high - low) * i) / (points - 1),
          ),
        },
      });
    } else if (mc)
      run({
        key: "monte-carlo",
        input: {
          ...base,
          seed,
          samples,
          bins,
          inputs: inputs.map(({ driver, distribution }) => ({
            driver,
            distribution,
          })),
        },
      });
    else
      run({
        key: "tornado",
        input: {
          ...base,
          factors: inputs.map(({ driver, low, high }) => ({
            driver,
            low,
            high,
          })),
        },
      });
  }
  return (
    <section>
      <h3>Studies · Illustrative scenarios</h3>
      <p>Scenario ranges are illustrative, not measured probabilities.</p>
      <div className="tea-tools">
        {(Object.keys(tabs) as Tab[]).map((k) => (
          <button key={k} aria-pressed={tab === k} onClick={() => reset(k)}>
            {tabs[k]}
          </button>
        ))}
      </div>
      <PickOne
        label="KPI"
        value={metric}
        items={Object.keys(names) as Kpi[]}
        display={(v) =>
          v === "levelized_cost" ? draft.product.metric : names[v]
        }
        set={(v) => {
          setMetric(v);
          clear();
        }}
      />
      <button onClick={() => reset(tab)}>Illustrative defaults · ±10%</button>
      {inputs.map((x, i) => {
        const a = x.distribution;
        const replace = (v: Partial<Input>) =>
          update(inputs.map((y, j) => (j === i ? { ...x, ...v } : y)));
        const choices = all.filter(
          (y) =>
            !inputs.some(
              (z, j) =>
                i !== j &&
                z.driver.path === y.driver.path &&
                z.driver.kind === y.driver.kind,
            ),
        );
        return (
          <fieldset key={i}>
            <PickOne
              label="Driver"
              value={x.driver.path}
              items={choices.map((y) => y.driver.path)}
              display={(v) => {
                const y = choices.find((z) => z.driver.path === v)!;
                return (
                  y.label +
                  (y.resolve ? " · Flowsheet re-solve" : " · Algebraic")
                );
              }}
              set={(v) => replace(choices.find((y) => y.driver.path === v)!)}
            />
            {mc && (
              <PickOne
                label="Distribution"
                display={title}
                items={["triangular", "uniform", "normal"] as const}
                value={a.kind}
                set={(kind) =>
                  replace({
                    distribution:
                      kind === "normal"
                        ? { kind, mean: x.value, std: Math.abs(x.value) * 0.1 }
                        : kind === "uniform"
                          ? { kind, low: x.low, high: x.high }
                          : { kind, low: x.low, mode: x.value, high: x.high },
                  })
                }
              />
            )}
            <div className="tea-fields">
              {mc ? (
                Object.entries(a).map(
                  ([k, v]) =>
                    typeof v === "number" && (
                      <Num
                        key={k}
                        label={title(k)}
                        value={v}
                        set={(n) => replace({ distribution: { ...a, [k]: n } })}
                      />
                    ),
                )
              ) : (
                <>
                  <Num
                    label="Low"
                    value={x.low}
                    set={(low) => replace({ low })}
                  />
                  <Num
                    label="High"
                    value={x.high}
                    set={(high) => replace({ high })}
                  />
                </>
              )}
            </div>
            {!one && (
              <button onClick={() => update(inputs.filter((y) => x !== y))}>
                Remove driver
              </button>
            )}
          </fieldset>
        );
      })}
      {(!one || !inputs.length) && inputs.length < all.length && (
        <button
          onClick={() =>
            update([
              ...inputs,
              all.find(
                (x) => !inputs.some((y) => y.driver.path === x.driver.path),
              )!,
            ])
          }
        >
          Add driver
        </button>
      )}
      <div className="tea-fields">
        {one && (
          <Num
            label="Points"
            step="1"
            value={points}
            set={(v) => {
              setPoints(v);
              clear();
            }}
          />
        )}
        {mc && (
          <>
            <Num
              label="Samples"
              step="1"
              value={samples}
              set={(v) => {
                setSamples(v);
                clear();
              }}
            />
            <Num
              label="Seed"
              step="1"
              value={seed}
              set={(v) => {
                setSeed(v);
                clear();
              }}
            />
            <Num
              label="Bins"
              step="1"
              value={bins}
              set={(v) => {
                setBins(v);
                clear();
              }}
            />
          </>
        )}
      </div>
      <p>
        {inputs.some((x) => x.resolve)
          ? "Flowsheet re-solve · up to " + solves + " cases plus base"
          : "Algebraic · one base solve"}
      </p>
      {!valid && <p>Choose drivers and enter valid ranges and counts.</p>}
      <button
        className="tea-primary"
        disabled={disabled || !valid}
        onClick={launch}
      >
        Run {tabs[tab]}
      </button>
      {result && (
        <StudyResults
          study={result}
          labels={result.drivers.map(
            (d) => all.find((x) => x.driver.path === d.path)?.label ?? "Input",
          )}
        />
      )}
    </section>
  );
}
