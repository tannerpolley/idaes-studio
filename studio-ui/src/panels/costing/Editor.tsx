import { useState } from "react";
import {
  quantities,
  type A,
  type Tag,
  type CostingSpec,
  type Packages,
  type Arg,
  type Kwarg,
  type PackageId,
} from "../../api/costing";
import { formatUnitName } from "../../utils/engineeringFormat";
import { Badge, Num, PickOne, friendly, targetLabel, title } from "./common";
const example = (value: number): A => ({ value, provenance: "illustrative" });
const packages = {
  idaes_sslw: "IDAES SSLW",
  prommis: "PrOMMiS",
  watertap: "WaterTAP",
  custom: "Project costing",
};
const packageFactor = (pkg: PackageId): A => ({
  value: 1,
  provenance: "library_default",
  source: packages[pkg] + " native installation",
});
function StringList({
  label,
  value,
  set,
}: {
  label: string;
  value: string[] | null;
  set: (v: string[]) => void;
}) {
  const [text, setText] = useState<string>();
  return (
    <label>
      {label}
      <input
        value={text ?? value?.join(", ") ?? ""}
        onChange={(e) => {
          setText(e.target.value);
          set(
            e.target.value
              .split(",")
              .map((v) => v.trim())
              .filter(Boolean),
          );
        }}
        onBlur={() => setText(undefined)}
      />
    </label>
  );
}
function index(data: Packages, year: number): A {
  const found = data.indices.find((i) => i.year === year);
  return found
    ? {
        value: found.cepci,
        source: "IDAES USD " + year,
        provenance: "library_default",
      }
    : example(NaN);
}
export function preset(data: Packages): CostingSpec {
  const pkg = data.packages.find((p) => p.available);
  const year = pkg?.base_year ?? data.indices.at(-1)?.year ?? NaN;
  const native = pkg?.id === "watertap" || pkg?.id === "prommis";
  return {
    package: pkg?.id ?? "idaes_sslw",
    scope: {
      isbl: "Mapped equipment only",
      osbl: "Excluded",
      provenance: "illustrative",
    },
    basis: {
      base_currency: "USD",
      base_year: year,
      target_year: year,
      cepci_base: index(data, year),
      cepci_target: index(data, year),
    },
    finance: {
      lifetime_years: example(20),
      discount_rate: example(0.08),
      tax_rate: example(0.21),
      operating_hours: example(8000),
      installation: {
        kind: native ? "package" : "lang",
        factor: native && pkg ? packageFactor(pkg.id) : example(3),
      },
      working_capital_fraction: example(0.1),
      fixed_om_fraction: example(0.03),
      depreciation_years: example(10),
    },
    units: {},
    utilities: {},
    product: {
      metric: "MPSP",
      target: "",
      unit: "mol",
      provenance: "illustrative",
    },
  };
}
function changed(tag: Tag) {
  tag.provenance = "illustrative";
  delete tag.source;
}
function Source({
  label,
  tag,
  save,
}: {
  label: string;
  tag: Tag;
  save: () => void;
}) {
  return (
    <div className="tea-source">
      <Badge tag={tag.provenance} />
      <input
        aria-label={label + " source"}
        placeholder="Source or reference"
        value={tag.source ?? ""}
        onChange={(e) => {
          tag.provenance = "illustrative";
          if (e.target.value.trim()) tag.source = e.target.value;
          else delete tag.source;
          save();
        }}
      />
      {tag.provenance === "illustrative" && tag.source?.trim() && (
        <button
          aria-label={"Confirm " + label + " source"}
          onClick={() => {
            tag.provenance = "user_supplied";
            save();
          }}
        >
          Confirm source
        </button>
      )}
    </div>
  );
}
export function Editor({
  data,
  draft,
  set,
}: {
  data: Packages;
  draft: CostingSpec;
  set: (d: CostingSpec) => void;
}) {
  const [id, setId] = useState("");
  const d = structuredClone(draft),
    { basis: b, finance: f, product: p } = d;
  const pkg = data.packages.find((x) => x.id === d.package);
  const save = () => set(d);
  function edit(tag: Tag, fn: () => void) {
    changed(tag);
    fn();
    save();
  }
  function resetPrices() {
    if (p.sale_price) changed(p.sale_price);
    Object.values(d.utilities).forEach((u) => changed(u.rate));
  }
  const source = (tag: Tag, label: string) => (
    <Source label={label} tag={tag} save={save} />
  );
  const amount = (label: string, a: A, integer = false) => (
    <div key={label}>
      <Num
        label={label}
        value={a.value}
        step={integer ? "1" : "any"}
        set={(v) => edit(a, () => (a.value = v))}
      />
      {source(a, label.startsWith("CEPCI") ? label : label.split(" · ")[0])}
    </div>
  );
  function target(label: string, value: string, set: (v: string) => void) {
    return (
      <PickOne
        label={label}
        value={value}
        items={data.targets.map((x) => x.target)}
        display={(v) => {
          const t = data.targets.find((x) => x.target === v)!;
          return targetLabel(t);
        }}
        set={set}
      />
    );
  }
  function argument(a: Arg, value: Kwarg | null, set: (v: Kwarg) => void) {
    const label = friendly(a.label, "Setting") + (a.required ? " *" : "");
    switch (a.kind) {
      case "target":
        return target(
          label,
          (value as { target: string })?.target ?? "",
          (setTarget) => set({ target: setTarget }),
        );
      case "boolean":
        return (
          <PickOne
            label={label}
            items={["Yes", "No"]}
            value={value === null ? "" : value ? "Yes" : "No"}
            set={(v) => set(v === "Yes")}
          />
        );
      case "enum":
        return (
          <PickOne
            label={label}
            items={a.choices}
            display={title}
            value={String(value ?? "")}
            set={set}
          />
        );
      case "strings":
        return (
          <StringList
            label={label}
            value={value as string[] | null}
            set={set}
          />
        );
      case "quantity": {
        const q = value as { value: number; unit: string } | null;
        return (
          <>
            <Num
              label={label}
              value={q?.value ?? NaN}
              set={(v) => set({ value: v, unit: q?.unit ?? "" })}
            />
            <label>
              Units
              <input
                value={q?.unit ?? ""}
                onChange={(e) =>
                  set({ value: q?.value ?? NaN, unit: e.target.value })
                }
              />
            </label>
          </>
        );
      }
      default:
        return (
          <Num
            label={label}
            value={typeof value === "number" ? value : NaN}
            step={a.kind === "integer" ? "1" : "any"}
            set={set}
          />
        );
    }
  }
  return (
    <>
      <PickOne<PackageId>
        label="Costing package"
        items={data.packages.map((x) => x.id)}
        value={d.package}
        display={(v) =>
          packages[v] +
          (data.packages.find((x) => x.id === v)?.available
            ? ""
            : " · Unavailable")
        }
        set={(v) => {
          d.package = v;
          const year = data.packages.find((x) => x.id === v)?.base_year;
          if (year && data.indices.some((i) => i.year === year)) {
            b.base_year = year;
            b.cepci_base = index(data, year);
          }
          if (v === "watertap" || v === "prommis")
            f.installation = { kind: "package", factor: packageFactor(v) };
          else if (f.installation.kind === "package")
            f.installation = { kind: "lang", factor: example(3) };
          save();
        }}
      />
      {pkg?.available ? (
        <p>Available {pkg.version} · Check mappings after changing packages.</p>
      ) : (
        <p role="alert">
          {friendly(pkg?.reason, "This package is unavailable.")}
        </p>
      )}
      <details open>
        <summary>Scope & price basis</summary>
        {(["isbl", "osbl"] as const).map((k) => (
          <label key={k}>
            {k.toUpperCase()}
            <input
              value={d.scope[k]}
              onChange={(e) =>
                edit(d.scope, () => (d.scope[k] = e.target.value))
              }
            />
          </label>
        ))}
        {source(d.scope, "Scope")}
        {(["base", "target"] as const).map((k) => {
          const year = `${k}_year` as const,
            idx = `cepci_${k}` as const,
            a = b[idx];
          return (
            <div key={k}>
              <Num
                label={k === "base" ? "Base year · USD" : "Target year · USD"}
                step="1"
                value={b[year]}
                set={(v) => {
                  if (k === "target") resetPrices();
                  b[year] = v;
                  b[idx] = index(data, v);
                  save();
                }}
              />
              {amount("CEPCI · " + k, a)}
              {(a.value < 50 || a.value > 1500) && (
                <p role="alert">
                  Unusual index. Confirm its source before continuing.
                </p>
              )}
            </div>
          );
        })}
      </details>
      <details open>
        <summary>Equipment · {Object.keys(d.units).length} mapped</summary>
        {Array.from(
          new Set([
            ...Object.keys(d.units),
            ...(pkg?.methods.flatMap((m) => m.unit_ids) ?? []),
          ]),
        ).map((key) => {
          const unit = d.units[key],
            methods =
              pkg?.methods.filter((m) => m.unit_ids.includes(key)) ?? [],
            method = methods.find((m) => m.id === unit?.method);
          return (
            <div key={key}>
              <PickOne
                label={formatUnitName(key)}
                items={["", ...methods.map((m) => m.id)]}
                value={unit?.method ?? ""}
                display={(v) =>
                  v
                    ? friendly(
                        methods.find((m) => m.id === v)?.label,
                        "Equipment method",
                      )
                    : "Excluded"
                }
                set={(v) => {
                  if (v)
                    d.units[key] = {
                      method: v,
                      kwargs: {},
                      provenance: "illustrative",
                    };
                  else delete d.units[key];
                  save();
                }}
              />
              {unit && (
                <>
                  {method?.kwargs.map((a) => (
                    <div key={a.name}>
                      {argument(a, unit.kwargs?.[a.name] ?? a.default, (v) =>
                        edit(unit, () => {
                          (unit.kwargs ??= {})[a.name] = v;
                        }),
                      )}
                      {unit.kwargs?.[a.name] !== undefined ? (
                        <button
                          onClick={() =>
                            edit(unit, () => delete unit.kwargs![a.name])
                          }
                        >
                          Reset setting
                        </button>
                      ) : (
                        a.default !== null && <Badge tag="library_default" />
                      )}
                    </div>
                  ))}
                  {source(unit, formatUnitName(key))}
                </>
              )}
            </div>
          );
        })}
      </details>
      <details open>
        <summary>Product</summary>
        <PickOne
          label="Cost metric"
          items={["MPSP", "LCOW", "LCOE"] as const}
          value={p.metric}
          set={(v) =>
            edit(p, () => {
              if (p.sale_price) changed(p.sale_price);
              p.metric = v;
              if (v !== "MPSP") p.unit = v === "LCOW" ? "m**3" : "kWh";
            })
          }
        />
        {target("Product flow", p.target, (v) => edit(p, () => (p.target = v)))}
        {p.metric === "MPSP" ? (
          <PickOne
            label="Product unit"
            items={quantities}
            value={p.unit}
            set={(v) =>
              edit(p, () => {
                if (p.sale_price) changed(p.sale_price);
                p.unit = v;
              })
            }
          />
        ) : (
          friendly(p.unit)
        )}
        {source(p, "Product")}
        <label>
          <input
            type="checkbox"
            checked={!!p.sale_price}
            onChange={(e) => {
              p.sale_price = e.target.checked ? example(NaN) : null;
              save();
            }}
          />
          Include sale price
        </label>
        {p.sale_price &&
          amount(
            "Sale price · USD " + b.target_year + "/" + friendly(p.unit),
            p.sale_price,
          )}
      </details>
      <details>
        <summary>Utilities & feed · {Object.keys(d.utilities).length}</summary>
        {Object.entries(d.utilities).map(([key, u]) => (
          <fieldset key={key}>
            <legend>{friendly(key)}</legend>
            <PickOne
              label="Category"
              display={title}
              items={
                [
                  "electricity",
                  "steam",
                  "cooling_water",
                  "fuel",
                  "feedstock",
                ] as const
              }
              value={u.kind}
              set={(v) => edit(u.rate, () => (u.kind = v))}
            />
            {u.terms.map((term, i) => (
              <div key={i}>
                {target("Flow " + (i + 1), term.target, (v) =>
                  edit(u.rate, () => (term.target = v)),
                )}
                <PickOne
                  label="Direction"
                  items={["+ Consumption", "− Negative duty"]}
                  value={term.sign === 1 ? "+ Consumption" : "− Negative duty"}
                  set={(v) =>
                    edit(u.rate, () => (term.sign = v.startsWith("+") ? 1 : -1))
                  }
                />
                {u.terms.length > 1 && (
                  <button
                    onClick={() => edit(u.rate, () => u.terms.splice(i, 1))}
                  >
                    Remove flow
                  </button>
                )}
              </div>
            ))}
            <button
              onClick={() =>
                edit(u.rate, () => u.terms.push({ target: "", sign: 1 }))
              }
            >
              Add flow
            </button>
            <PickOne
              label="Quantity unit"
              items={quantities}
              value={u.unit}
              set={(v) => edit(u.rate, () => (u.unit = v))}
            />
            {amount(
              friendly(key) +
                " rate · USD " +
                b.target_year +
                "/" +
                friendly(u.unit),
              u.rate,
            )}
            <button
              onClick={() => {
                delete d.utilities[key];
                save();
              }}
            >
              Remove item
            </button>
          </fieldset>
        ))}
        <label>
          New item name
          <input value={id} onChange={(e) => setId(e.target.value)} />
        </label>
        <button
          disabled={!/^[A-Za-z][A-Za-z0-9_]*$/.test(id) || id in d.utilities}
          onClick={() => {
            d.utilities[id] = {
              kind: "electricity",
              terms: [{ target: "", sign: 1 }],
              unit: "kWh",
              rate: example(NaN),
            };
            setId("");
            save();
          }}
        >
          Add item
        </button>
      </details>
      <details>
        <summary>Operations & finance</summary>
        <PickOne
          label="Utilization basis"
          value={f.operating_hours ? "Hours" : "Capacity factor"}
          items={["Hours", "Capacity factor"]}
          set={(v) => {
            const { capacity_factor, operating_hours, ...rest } = f;
            d.finance =
              v === "Hours"
                ? {
                    ...rest,
                    operating_hours: example(capacity_factor!.value * 8760),
                  }
                : {
                    ...rest,
                    capacity_factor: example(operating_hours!.value / 8760),
                  };
            save();
          }}
        />
        {f.operating_hours
          ? amount("Operating hours · h/year", f.operating_hours)
          : amount("Capacity factor · fraction", f.capacity_factor)}
        {amount("Lifetime · years", f.lifetime_years, true)}
        {amount("WACC · fraction", f.discount_rate)}
        {amount("Tax · fraction", f.tax_rate)}
        <PickOne
          label="Installation"
          display={title}
          items={
            d.package === "watertap" || d.package === "prommis"
              ? (["package"] as const)
              : (["lang", "tic", "bare_module"] as const)
          }
          value={f.installation.kind}
          set={(v) =>
            edit(f.installation.factor, () => {
              f.installation.kind = v;
              if (v === "package") f.installation.factor = packageFactor(d.package);
            })
          }
        />
        {f.installation.kind !== "package" ? (
          amount("Installation factor · ×", f.installation.factor)
        ) : (
          <>
            Package factor · 1× <Badge tag={f.installation.factor.provenance} />
          </>
        )}
        {amount("Working capital · fraction", f.working_capital_fraction)}
        {amount("Fixed O&M · fraction/year", f.fixed_om_fraction)}
        {amount("Depreciation · years", f.depreciation_years, true)}
      </details>
    </>
  );
}
