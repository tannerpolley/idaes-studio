import { icons } from "./registry";
export { icons };
const aliases: Record<string, string> = {
  separator: "splitter",
  cstr: "reactor_c",
  equilibriumreactor: "reactor_e",
  gibbsreactor: "reactor_g",
  pfr: "reactor_pfr",
  stoichiometricreactor: "reactor_s",
  pressurechanger: "compressor_1",
  heatexchanger: "heat_exchanger_1",
  turbine: "expander_1",
};
const fallback =
  '<svg viewBox="0 0 80 48" fill="none" stroke="currentColor" stroke-width="2"><path d="M2 24h14m48 0h14M16 6h48v36H16zM16 42 64 6"/></svg>';
export function iconFor(type: string) {
  const key = type
    .split(/[:/]/)
    .pop()!
    .replace(/\.svg$/, "")
    .toLowerCase();
  return Object.hasOwn(icons, key)
    ? icons[key]
    : (icons[aliases[key] ?? key + "_1"] ?? fallback);
}
