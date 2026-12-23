import type { UnitSystem } from "../state/studioStore";
import { catalogName, words } from "./catalogNames";
const tags: Record<string, string> = {
  RO: "Reverse Osmosis",
  ERD: "Energy Recovery Device",
  NF: "Nanofiltration",
  UF: "Ultrafiltration",
  FWH: "Feedwater Heater",
  SX: "Solvent Extraction",
  T_FEED: "Toluene Feed",
  H_FEED: "Hydrogen Feed",
  TOL_BOT: "Toluene Bottoms",
  BENZ: "Benzene Product",
  FUEL: "Fuel Gas Purge",
  M101: "Feed Mixer",
  H101: "Reactor Preheater",
  R101: "HDA Reactor",
  F101: "High-Pressure Flash",
  S101: "Purge Splitter",
  C101: "Recycle Compressor",
  MEM101: "H₂ Membrane",
  C102: "Permeate Compressor",
  F102: "Benzene Flash",
};
export function formatUnitName(id: string, typeId?: string) {
  const key = id.replace(/^fs\./, "");
  if (Object.hasOwn(tags, key)) return tags[key];
  const numbered = key.match(/^(.+?)(?:_|-)?(\d+)$/);
  if (numbered) {
    const [, base, index] = numbered;
    if (base === "P") return "Pump " + Number(index);
    if (Object.hasOwn(tags, base)) return tags[base] + " " + Number(index);
    if (typeId && base.length === 1)
      return catalogName(typeId) + " " + Number(index);
    if (/[A-Z].*[A-Z]/.test(base) && !base.includes("_") && /[a-z]/.test(base))
      return catalogName(base) + " " + Number(index);
  }
  if (/^HX_[A-Z]/.test(key)) return words(key.slice(3)) + " Heat Exchanger";
  return words(key);
}
export function formatStreamName(id: string) {
  const key = id.replace(/^fs\./, "");
  const port = key
    .replace(/^(?:s|a|stream|arc)_/i, "")
    .match(/^(.+)_(in|out)$/i);
  if (port)
    return (
      formatUnitName(port[1]) +
      (port[2].toLowerCase() === "in" ? " Inlet" : " Outlet")
    );
  const n = key.match(/^(?:a|s|stream|arc)_?(\d+)$/i);
  return n
    ? "Stream " + Number(n[1])
    : words(key.replace(/^(?:s|a|stream|arc)_/i, "")) + " Stream";
}
export function nextStreamName(arcs: readonly { name: string }[]) {
  let highest = 0;
  for (const { name } of arcs) {
    const match = formatStreamName(name).match(/^Stream (\d+)$/);
    if (match) highest = Math.max(highest, Number(match[1]));
  }
  return "S" + (highest + 1);
}
export function actorName(actor: string) {
  return /^(mcp|assistant|ai|chat)/i.test(actor)
    ? "AI Assistant"
    : /^(server|watcher|system)$/i.test(actor)
      ? "System"
      : "User";
}
export function message(text: string) {
  return text
    .replace(/\bMCP:[\w.-]+/gi, "AI Assistant")
    .replace(/(?:idaes|custom)\.[\w.]+:\w+/g, catalogName)
    .replace(/\b[A-Z][a-z]+(?:[A-Z][A-Za-z0-9]*)+\b/g, catalogName)
    .replace(/\bfs\.[\w]+(?:\[[^\]]*\])?(?:\.[\w]+(?:\[[^\]]*\])?)*/g, qualified)
    .replace(/\b(?:[aAsS]\d+|\w+_\w+|[A-Z]+\d+|BENZ|FUEL)\b/g, (k) =>
      Object.hasOwn(tags, k)
        ? tags[k]
        : /^[as]\d+$/i.test(k)
          ? formatStreamName(k)
          : label(k),
    );
}
const labels: Record<string, string> = {
  dof: "Degrees of Freedom",
  dof_after: "Degrees of Freedom After Changes",
  dof_before: "Degrees of Freedom Before Changes",
  state_seq: "Model Update",
  rev: "Revision",
  loss_max: "Maximum Hydrogen Loss",
  purity_min: "Minimum Benzene Purity",
  rate_min: "Minimum Benzene Rate",
  profit_vs_h2_loss: "Profit vs. Hydrogen Loss",
  epsilon_constraint: "Trade-off Curve (Pareto)",
  set_spec: "Specification updated",
  unfix_spec: "Specification released",
  apply_flowsheet_patch: "Flowsheet updated",
  model_state_updated: "Specification updated",
  topology_changed: "Flowsheet updated",
  solve_started: "Simulation started",
  solve_finished: "Simulation finished",
  run_diagnostics: "Run Diagnostics",
  fixed_out_of_bounds: "Specification Outside Limits",
  enthalpy_balances: "Energy Balance",
  energy_balances: "Energy Balance",
  material_balances: "Material Balance",
  phase_equilibrium: "Phase Equilibrium",
  equilibrium_constraint: "Phase Equilibrium",
  conversion_eq: "Reaction Conversion",
  membrane_transport: "Membrane Transport",
  transport: "Membrane Transport",
  conversion_constraint: "Reaction Conversion",
  flow_mol_phase: "Molar Flow",
  flow_mol_phase_comp: "Molar Flow",
  flow_mass_phase_comp: "Mass Flow",
  conc_mass_phase_comp: "Concentration",
  mass_frac_phase_comp: "Mass Fraction",
  A_comp: "Water Permeability",
  B_comp: "Salt Permeability",
  mass_frac_comp: "Mass Fraction",
  mole_frac_phase_comp: "Mole Fraction",
  phase_frac: "Phase Fraction",
  enth_mol_phase: "Molar Enthalpy",
  vap_outlet: "Vapor Outlet",
  liq_outlet: "Liquid Outlet",
  flow_mol: "Molar Flow",
  flow_mass: "Mass Flow",
  flow_mass_comp: "Mass Flow",
  flow_vol: "Volumetric Flow",
  conc_mass_comp: "Concentration",
  enth_mass: "Specific Enthalpy",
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

const hiddenSegments = new Set([
  "properties",
  "control_volume",
  "state",
  "outlet_state_block",
]);

function formatIndexParts(index: string, key: string) {
  if (!index) return [];
  const raw = index.split(",").map((part) => part.trim()).filter(Boolean);
  if (!raw.length) return [];
  const hasLeadingTime =
    raw.length > 1 && Number.isFinite(Number(raw[0])) && Number(raw[0]) === 0;
  const parts = hasLeadingTime ? raw.slice(1) : raw;
  return parts.flatMap((part, i) => {
    const num = Number(part);
    if (Number.isFinite(num)) {
      if (parts.length === 1 && !hasLeadingTime) return num === 0 ? [] : [part];
      if (!part.includes(".")) return [part];
      if (num === 0) return ["Inlet"];
      if (num === 1) return ["Outlet"];
      return [`x = ${Number(num.toPrecision(4))}`];
    }
    return [
      key.endsWith("_comp") && i === parts.length - 1
        ? componentLabel(part)
        : words(part),
    ];
  });
}

export function label(path: string) {
  if (/^a\d+$|^s\d+$/i.test(path) && !Object.hasOwn(tags, path))
    return formatStreamName(path);
  const clean = path.replace(/^fs\.[^.]+\.|^ECON\./, "");
  const parts = clean.split(/\.(?![^\[]*\])/);
  const leaf = parts.pop()!;
  const [, key, index] = leaf.match(/^([^[]+)(?:\[(.*)\])?$/) ?? ["", leaf, ""];
  const location = parts.flatMap((segment) => {
    const [, rawKey, segIndex] = segment.match(/^([^[]+)(?:\[(.*)\])?$/) ?? [
      "",
      segment,
      "",
    ];
    const mapped = rawKey
      .replace(/^properties_interface$/, "interface")
      .replace(/^properties_in$/, "inlet")
      .replace(/^properties_out$/, "outlet")
      .replace(/_state$/, "");
    const head = hiddenSegments.has(rawKey)
      ? []
      : [tags[mapped] ?? words(mapped)];
    return [...head, ...formatIndexParts(segIndex, rawKey)];
  });
  return [
    ...location,
    ...formatIndexParts(index, key),
    tags[key] ?? labels[key] ?? words(key),
  ]
    .filter(Boolean)
    .join(" ");
}
export function qualified(path: string) {
  if (!path.includes(".")) return label(path);
  if (/^fs\.[^.]+$/.test(path)) return label(path.slice(3));
  const unit =
    path.match(/^fs\.([^.]+)\./)?.[1] ??
    (Object.hasOwn(tags, path.split(".")[0]) ? path.split(".")[0] : undefined);
  return unit && unit !== "ECON"
    ? (/^[as]\d+$/i.test(unit) && !tags[unit]
        ? formatStreamName(unit)
        : formatUnitName(unit)) +
        " · " +
        label(path.startsWith("fs.") ? path : "fs." + path)
    : label(path);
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
  if (["kg*m**2/s**2/kg", "m**2/s**2"].includes(s)) return "J/kg";
  if (s === "kg*m**2/s**3") return "W";
  if (["kg*m**2/mol/s**2", "kg*m**2/(mol*s**2)"].includes(s)) return "J/mol";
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
  psia: 6894.757293168,
  "BTU/h": 0.29307107,
  "lbmol/h": 0.125997881,
  "kg/h": 1 / 3600,
  "m³/h": 1 / 3600,
  "lb/h": 1.259978805e-4,
  "ft³/h": 7.86579072e-6,
  "kJ/kmol": 1,
  "BTU/lbmol": 2.326,
  "ft²": 0.09290304,
  ft: 0.3048,
  "lb/ft³": 16.01846337,
  bar: 1e5,
  kPa: 1e3,
  atm: 101325,
  kW: 1e3,
  MW: 1e6,
  "kmol/h": 1 / 3.6,
};
export function convert(value: number, from: string, to: string) {
  if (from === to) return value;
  const base =
    from === "°F"
      ? ((value - 32) * 5) / 9 + 273.15
      : from === "°C"
        ? value + 273.15
        : value * (scale[from] ?? 1);
  return Number(
    (to === "°F"
      ? ((base - 273.15) * 9) / 5 + 32
      : to === "°C"
        ? base - 273.15
        : base / (scale[to] ?? 1)
    ).toPrecision(14),
  );
}
export function measurement(
  value: number | null | undefined,
  raw?: string | null,
  system?: UnitSystem,
) {
  if (value == null) return "—";
  const unit = system ? displayUnit(raw, system) : units(raw)[0],
    n = Number(convert(value, unitName(raw), unit).toPrecision(5));
  return (
    (unit === "bar" && Number.isInteger(n) ? n.toFixed(1) : String(n)) +
    (unit === "—" ? "" : " " + unit)
  );
}

const displayUnits: Record<string, [string, string]> = {
  Pa: ["bar", "psia"],
  K: ["°C", "°F"],
  W: ["kW", "BTU/h"],
  "mol/s": ["kmol/h", "lbmol/h"],
  "kg/s": ["kg/h", "lb/h"],
  "m³/s": ["m³/h", "ft³/h"],
  "J/mol": ["kJ/kmol", "BTU/lbmol"],
  "m²": ["m²", "ft²"],
  m: ["m", "ft"],
  "kg/m³": ["kg/m³", "lb/ft³"],
};
export function displayUnit(
  raw: string | null | undefined,
  system: UnitSystem,
) {
  const base = unitName(raw);
  return system === "SI"
    ? base
    : (displayUnits[base]?.[system === "Metric" ? 0 : 1] ?? base);
}
function title(name: string) {
  return name
    .split(/[_\s-]+/)
    .map((part) =>
      /^(hda|vle|bt|eos|[b-df-hj-np-tv-z]{1,3})$/i.test(part)
        ? part.toUpperCase()
        : part.charAt(0).toUpperCase() + part.slice(1).toLowerCase(),
    )
    .join(" ");
}
export function packageLabel(name: string) {
  const key = name.replace(/^fs\./, "");
  const packages: Record<string, string> = {
    iapws: "Steam Tables (IAPWS-95)",
    prop_water: "Steam Tables (IAPWS-95)",
    btx: "BTX Ideal VLE",
    flue_gas: "Flue Gas",
    seawater: "Seawater Properties",
    nacl: "NaCl Brine",
    mcas: "Multi-Component Aqueous",
    leach_solution: "Leach Solution",
    leach_solids: "Leach Solids",
    solvent_extraction: "Solvent Extraction",
    organic_phase: "Organic Solvent",
    bt_vle: "Benzene–Toluene VLE",
    bt_vapor: "Benzene–Toluene Vapor",
    bt_liquid: "Benzene–Toluene Liquid",
    hda_vle: "HDA Vapor–Liquid",
  };
  if (Object.hasOwn(packages, key)) return packages[key];
  return title(key.replace(/(^|_)rxn$/i, "$1Reactions"));
}
export function componentLabel(name: string) {
  if (/^(NaCl|NaOH|HCl)$/.test(name)) return name;
  return /^[A-Z][A-Za-z]*\d[\dA-Za-z]*$/.test(name)
    ? name.replace(/\d/g, (n) => "₀₁₂₃₄₅₆₇₈₉"[Number(n)])
    : title(name);
}
export function eosLabel(code: string) {
  return title(code).replaceAll(" ", "–");
}
const toolNames: Record<string, string> = {
  apply_flowsheet_patch: "Edit Flowsheet",
  inspect_model: "Inspect Model",
  run_diagnostics: "Run Diagnostics",
  catalog_search: "Search Equipment Catalog",
  solve_flowsheet: "Solve Flowsheet",
  initialize_flowsheet: "Initialize Flowsheet",
  snapshot_manage: "Manage Snapshots",
  reload_workspace: "Reload Workspace",
  export_python: "Export Model Script",
  exec_kernel_python: "Run Custom Code",
  cancel_job: "Stop Job",
};
export function toolLabel(name: string) {
  return toolNames[name] ?? label(name);
}
