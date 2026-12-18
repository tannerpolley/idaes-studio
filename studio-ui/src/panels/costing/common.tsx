import type { P, Kpi } from "../../api/costing";
export const names: Record<Kpi, string> = {
  total_capex: "Total CAPEX",
  annual_opex: "Annual OPEX",
  levelized_cost: "Levelized product cost",
  npv: "NPV",
  irr: "IRR",
  annualized_capex: "Annualized CAPEX",
};
export function friendly(
  s: string | null | undefined,
  fallback = "Unavailable",
) {
  if (
    !s ||
    /\b(MCP|JSON|API|schema|endpoint|patch|op|traceback|HTTP|FastAPI|Python|a0\d|StoichiometricReactor|GenericParameterBlock)\b|\w\.[a-zA-Z_]|\bfs\.|\b(?:cost|flow|work|heat|properties)_\w+|\[|\w+(Error|Exception|Block|Data)\b/i.test(
      s,
    )
  )
    return fallback;
  return s.replaceAll("_", " ").replaceAll("m**3", "m³");
}
export function Badge({ tag }: { tag: P }) {
  return (
    <small className={tag}>
      {
        {
          illustrative: "Illustrative",
          user_supplied: "User-supplied",
          library_default: "Library default",
        }[tag]
      }
    </small>
  );
}
export function Num({
  label,
  value,
  set,
  step = "any",
}: {
  label: string;
  value: number;
  set: (v: number) => void;
  step?: string;
}) {
  return (
    <label>
      {label}
      <input
        required
        type="number"
        step={step}
        value={Number.isFinite(value) ? value : ""}
        onChange={(e) => set(e.target.valueAsNumber)}
      />
    </label>
  );
}
export function PickOne<T extends string>({
  label,
  value,
  items,
  set,
  display = friendly,
}: {
  label: string;
  value: T;
  items: readonly T[];
  set: (v: T) => void;
  display?: (v: T) => string;
}) {
  return (
    <label>
      {label}
      <select value={value} onChange={(e) => set(e.target.value as T)}>
        {!items.includes(value) && (
          <option value={value}>
            {value ? "Unavailable selection" : "Choose…"}
          </option>
        )}
        {items.map((x) => (
          <option key={x} value={x}>
            {display(x)}
          </option>
        ))}
      </select>
    </label>
  );
}
