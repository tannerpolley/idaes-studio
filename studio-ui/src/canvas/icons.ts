import { icons } from "./registry";
export { icons };
const aliases: Record<string, string> = {
  reactor: "reactor_c",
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
  if (/(:|^)membrane$/i.test(type))
    return '<svg viewBox="0 0 70 64" fill="none" stroke="currentColor"><path d="M2 8H68V56H2Z"/><path d="M21 8V56M27 8V56M43 8V56M49 8V56"/></svg>';
  const key = type
    .split(/[:/]/)
    .pop()!
    .replace(/\.svg$/, "")
    .toLowerCase();
  return Object.hasOwn(icons, key)
    ? icons[key]
    : (icons[aliases[key] ?? key + "_1"] ?? fallback);
}

// The Inkscape exports include example flow arrows. Only the equipment
// geometry belongs in the node. React Flow owns all nozzles and arrows.
export function equipment(type: string) {
  return iconFor(type)
    .replace(/<defs>.*?<\/defs>/g, "")
    .replace(/<(?:path|line|polygon)\b[^>]*marker-(?:start|end)[^>]*\/>/g, "");
}
