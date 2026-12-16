const labels: Record<string, string> = {
  flow_mol: "Molar Flow",
  flow_mass: "Mass Flow",
  enth_mol: "Molar Enthalpy",
  deltaP: "Pressure Drop",
  heat: "Heat Duty",
  heat_duty: "Heat Duty",
  work: "Shaft Work",
  work_mechanical: "Shaft Work",
  efficiency_isentropic: "Isentropic Efficiency",
  area: "Membrane Area",
  vapor_frac: "Vapor Fraction",
  extent_of_reaction: "Reaction Extent",
  rate_reaction_extent: "Reaction Extent",
  annual_profit: "Annual Profit",
  profit_millions: "Annual Profit",
  h2_loss: "Hydrogen Purge Loss",
  purity: "Benzene Purity",
  benzene_rate: "Benzene Production Rate",
  flow_mol_comp: "Molar Flow",
  mole_frac_comp: "Mole Fraction",
  split_fraction: "Split Fraction",
  T: "Temperature",
  P: "Pressure",
  F: "Molar Flow",
};
function title(s: string) {
  return s
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .replace(/[_.,]+/g, " ")
    .trim()
    .replace(/\b[a-z]/g, (c) => c.toUpperCase());
}
export function label(path: string) {
  const clean = path
    .replace(/^fs\.[^.]+\.|^ECON\./, "")
    .replace(/\[0(?:\.0)?\]/g, "")
    .replace(/\[0(?:\.0)?,/g, "[");
  const parts = clean.split(".");
  const leaf = parts.pop()!;
  const [, key, index] = leaf.match(/^([^[]+)(?:\[(.*)\])?$/) ?? ["", leaf, ""];
  const location = parts
    .filter(
      (p) =>
        ![
          "properties",
          "control_volume",
          "state",
          "outlet_state_block",
        ].includes(p),
    )
    .map((p) =>
      p
        .replace(/^properties_in$/, "inlet")
        .replace(/^properties_out$/, "outlet")
        .replace(/_state$/, "")
        .replace(/[\[\]]/g, " "),
    );
  return [
    ...location.map(title),
    index && title(index),
    labels[key] ?? title(key),
  ]
    .filter(Boolean)
    .join(" ");
}
export function qualified(path: string) {
  const unit = path.match(/^fs\.([^.]+)\./)?.[1];
  return unit && unit !== "ECON" ? unit + " · " + label(path) : label(path);
}
export function isInternal(name: string) {
  return /^fs\.(gas|liq|rxn)\.|(?:^|\.)(?:_|PR_)|(?:^|[._])(?:phase_frac|mole_frac_tdew|dh_|cp_|entr_)|(?:^|\.)(?:temperature_(?:dew|bubble)|pressure_(?:dew|bubble)|compress_fact|fug_coeff|dens_mol_phase|mole_frac_phase_comp)/i.test(
    name,
  );
}
export function isKeySpec(name: string) {
  return /(?:^|\.)(?:temperature|pressure|T|P|flow_mol(?:_comp)?|flow_mass|deltaP|heat_duty|heat|work|efficiency_isentropic|area|split_fraction|vapor_frac|extent_of_reaction|rate_reaction_extent|conversion)(?:\[|$)/.test(
    name,
  );
}
export function unitName(raw?: string | null) {
  const s = (raw ?? "").replace(/\s/g, "");
  if (!s || s === "dimensionless" || s === "1") return "—";
  if (["kg/m/s**2", "kg/(m*s**2)"].includes(s)) return "Pa";
  if (s === "kg*m**2/s**3") return "W";
  return s.replaceAll("**2", "²").replaceAll("**3", "³").replaceAll("*", "·");
}
const options: Record<string, string[]> = {
  Pa: ["bar", "kPa", "Pa", "atm"],
  K: ["K", "°C"],
  W: ["kW", "MW", "W"],
  "mol/s": ["mol/s", "kmol/h"],
};
export function units(raw?: string | null) {
  const name = unitName(raw);
  return options[name] ?? [name];
}
const scale: Record<string, number> = {
  bar: 1e5,
  kPa: 1e3,
  atm: 101325,
  kW: 1e3,
  MW: 1e6,
  "kmol/h": 1 / 3.6,
};
export function convert(value: number, from: string, to: string) {
  if (from === to) return value;
  const base = from === "°C" ? value + 273.15 : value * (scale[from] ?? 1);
  return Number(
    (to === "°C" ? base - 273.15 : base / (scale[to] ?? 1)).toPrecision(14),
  );
}
export function measurement(
  value: number | null | undefined,
  raw?: string | null,
) {
  if (value == null) return "—";
  const unit = units(raw)[0],
    n = Number(convert(value, unitName(raw), unit).toPrecision(5));
  return (
    (unit === "bar" && Number.isInteger(n) ? n.toFixed(1) : String(n)) +
    (unit === "—" ? "" : " " + unit)
  );
}
