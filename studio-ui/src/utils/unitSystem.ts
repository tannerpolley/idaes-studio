import type { UnitSystem } from "../state/studioStore";
import {
  convert,
  displayUnit,
  measurement,
  unitName,
  units,
} from "./engineeringFormat";
export { displayUnit, measurement };
export type { UnitSystem };
export const unitSystemLabels = {
  SI: "SI",
  Metric: "Metric (bar, °C)",
  Field: "Field (psia, °F)",
} as const;
type Raw = string | null | undefined;
export function unitChoices(raw: Raw, system: UnitSystem) {
  return [...new Set([displayUnit(raw, system), ...units(raw)])];
}
export function toDisplay(value: number, raw: Raw, system: UnitSystem) {
  return convert(value, unitName(raw), displayUnit(raw, system));
}
export function fromDisplay(value: number, shownUnit: string, raw: Raw) {
  return convert(value, shownUnit, unitName(raw));
}
export function formatQuantity(
  value: number | null | undefined,
  raw: Raw,
  system: UnitSystem,
) {
  return measurement(value, raw, system);
}
