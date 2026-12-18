import type { Profile, Product } from "../../api/distillation";
import { message } from "../../utils/engineeringFormat";

export function describe(
  text: string,
  fallback = "Check the column specifications and solve again.",
) {
  const clean = message(
    text
      .replace(/distillation:TrayColumn\b/g, "Studio tray distillation column")
      .replace(/distillation:\w+/g, "distillation column"),
  );
  return /\b(MCP|JSON|API|schema|endpoint|patch|op|a0\d)\b|fs\.|m\.dual|properties\[0|T_FEED|TOL_BOT|idaes\.models|StoichiometricReactor|GenericParameterBlock|_unit\b/.test(
    clean,
  )
    ? fallback
    : clean;
}
export const chemical = (name: string) =>
  describe(name.replaceAll("_", " "), "Component");
export const fmt = (v: number | null) =>
  v === null ? "—" : String(+v.toPrecision(6));
const duty = (v: number) => (v > 0 ? "+" : "") + fmt(v / 1000) + " kW";
export function Products({
  distillate,
  bottoms,
  vapor_product,
}: {
  distillate: Product;
  bottoms: Product;
  vapor_product?: Product | null;
}) {
  return Object.entries({
    Distillate: distillate,
    Bottoms: bottoms,
    "Vapor product": vapor_product,
  }).map(
    ([name, p]) =>
      p && (
        <section key={name}>
          <h4>
            {name} · {fmt(p.flow_mol_s)} mol/s
          </h4>
          <dl>
            {Object.entries(p.mole_frac).map(([key, x]) => (
              <div key={key}>
                <dt>{chemical(key)}</dt>
                <dd>{fmt(x * 100)} mol%</dd>
              </div>
            ))}
          </dl>
        </section>
      ),
  );
}
export function Summary({ column: c, summary: s, status }: Profile) {
  const b = s?.balances;
  const errors = Object.values(b?.relative_component ?? {}).filter(
    (v): v is number => v !== null && Number.isFinite(v),
  );
  const unavailable =
    !errors.length ||
    Object.entries(b?.component_residual_mol_s ?? {}).some(
      ([name, residual]) =>
        residual !== 0 && !Number.isFinite(b?.relative_component[name]),
    );
  const badge =
    status === "failed" || b?.passed === false
      ? "Failed"
      : status === "converged" && b?.passed
        ? "Passed"
        : "Unverified";
  return (
    <>
      <dl>
        <div>
          <dt>Trays</dt>
          <dd>{c.number_of_trays}</dd>
        </div>
        <div>
          <dt>Feed stage</dt>
          <dd>
            {c.feed_tray_location + 1} (tray {c.feed_tray_location})
          </dd>
        </div>
        <div>
          <dt>Condenser</dt>
          <dd>{c.condenser_type === "totalCondenser" ? "Total" : "Partial"}</dd>
        </div>
        {s && (
          <>
            <div>
              <dt>Reflux ratio</dt>
              <dd>{fmt(s.reflux_ratio)}</dd>
            </div>
            <div>
              <dt>Boilup ratio</dt>
              <dd>{fmt(s.boilup_ratio)}</dd>
            </div>
            <div>
              <dt>Condenser duty</dt>
              <dd>{duty(s.condenser_duty_W)}</dd>
            </div>
            <div>
              <dt>Reboiler duty</dt>
              <dd>{duty(s.reboiler_duty_W)}</dd>
            </div>
          </>
        )}
      </dl>
      {s && <Products {...s} />}
      <h4>
        Balance closure{" "}
        <span className="closure" data-result={badge}>
          {badge}
        </span>
      </h4>
      {b && (
        <dl>
          {Object.entries({
            molar: b.relative_molar,
            mass: b.relative_mass,
            energy: b.relative_energy,
          }).map(([k, error]) => (
            <div key={k}>
              <dt>Relative {k} error</dt>
              <dd>{error.toExponential(3)}</dd>
            </div>
          ))}
          <div>
            <dt>Max component relative error</dt>
            <dd>
              {unavailable
                ? "Unavailable"
                : Math.max(...errors).toExponential(3)}
            </dd>
          </div>
        </dl>
      )}
    </>
  );
}
