import type { PropertyPackageInfo } from "../../api/contracts";
import type { MethodId, SourceInfo } from "../../api/databank";
import { eosLabel } from "../../utils/engineeringFormat";
export const methods: Record<MethodId, string> = {
  ideal: "Ideal (Raoult's law)",
  peng_robinson: "Peng–Robinson",
  srk: "Soave–Redlich–Kwong",
  nrtl: "NRTL activity model",
  uniquac: "UNIQUAC activity model",
  iapws95: "Water and steam (IAPWS-95)",
  helmholtz: "Reference fluid (Helmholtz)",
  epc_saft: "ePC-SAFT",
};
export const states: Record<string, string> = {
  FTPx: "Total flow, temperature, pressure, composition",
  FPhx: "Total flow, pressure, enthalpy, composition",
  FcTP: "Component flows, temperature, pressure",
  FcPh: "Component flows, pressure, enthalpy",
  FpcTP: "Phase component flows, temperature, pressure",
  PH: "Pressure, enthalpy",
  TPx: "Temperature, pressure, vapor fraction",
};
export const phases = { VL: "Vapor and liquid", L: "Liquid", V: "Vapor" };
export function equationLabel(code: string) {
  const key = code.toLowerCase();
  return key === "nrtl" || key === "uniquac" || key === "epc_saft"
    ? methods[key]
    : eosLabel(code);
}
/** The models of a package's phases. Phases of some methods only say "other". */
export function phaseEquationLabel(
  pkg: PropertyPackageInfo,
  code: string,
  method?: MethodId,
) {
  if (code !== "other") return equationLabel(code);
  if (method === "nrtl" || method === "uniquac") return equationLabel(method);
  return equationLabel(
    method === "epc_saft" || pkg.provenance ? "epc_saft" : code,
  );
}

export function sourceLabel(id: string | null, sources: SourceInfo[]) {
  return sources.find((s) => s.id === id)?.title ?? id ?? "—";
}

export function formatNumericValue(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return "—";
  return value === 0 ? "0" : String(Number(value.toPrecision(7)));
}
