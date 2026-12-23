import type {
  ModelProjection,
  StudioManifest,
  VariableInfo,
} from "../api/contracts";
import type { UnitSystem } from "../state/studioStore";
import { isInternal, unitName } from "./engineeringFormat";

const bare = (name: string) => name.replace(/^fs\./, "");

function unitNames(model: ModelProjection | null | undefined) {
  const units: unknown = model?.topology?.units;
  return Array.isArray(units)
    ? units.map((u) => bare(typeof u === "string" ? u : String(u?.name)))
    : Object.keys(units ?? {});
}

/** Whether a variable belongs to a property or reaction package. */
export function isPackageVariable(
  name: string,
  manifest: StudioManifest | null,
  model: ModelProjection | null | undefined,
) {
  const block = name.match(/^fs\.([^.[]+)(?:\[[^\]]*\])?\./)?.[1];
  if (!block) return false;
  if (manifest)
    return [
      ...(manifest.property_packages ?? []),
      ...(manifest.reaction_packages ?? []),
    ].some((p) => bare(p.name) === block);
  // Until the package list arrives, trust only blocks known to be equipment.
  const units = unitNames(model);
  return units.length > 0 && !units.includes(block);
}

/** The values fixed on the process itself, not the constants of its packages. */
export function activeProcessSpecs(
  model: ModelProjection | null | undefined,
  manifest: StudioManifest | null,
): VariableInfo[] {
  return (model?.variables ?? []).filter(
    (v) =>
      v.fixed &&
      !isInternal(v.name) &&
      !isPackageVariable(v.name, manifest, model),
  );
}

/** The variable itself, without the blocks that own it or its indices. */
const leafName = (name: string) =>
  name
    .replace(/\[[^\]]*\]/g, "")
    .split(".")
    .at(-1)!;

/**
 * Kelvin that is a coefficient or a difference, so 0 °C is not its origin.
 * A package holds such constants under any name, so there only a variable
 * named as a temperature is one.
 */
export function isTemperatureSpan(
  name: string,
  units?: string | null,
  isPackage = false,
) {
  if (unitName(units) !== "K") return false;
  const leaf = leafName(name);
  return (
    /(?:^|_)coeff(?:_|$)|(?:^|_)delta_?T(?:_|$)|delta_temperature/.test(leaf) ||
    (isPackage && !/^temperature(?:_|$)|^T(?:_|\d|$)/i.test(leaf))
  );
}

/** The unit system to show a named variable in. */
export const valueSystem = (
  name: string,
  units: string | null | undefined,
  system: UnitSystem,
  manifest: StudioManifest | null = null,
  model?: ModelProjection | null,
): UnitSystem =>
  isTemperatureSpan(name, units, isPackageVariable(name, manifest, model))
    ? "SI"
    : system;
