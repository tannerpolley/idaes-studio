import type { DiagnosticsReport, PropertyPackageInfo } from "./contracts";
import { sessionToken } from "./http";
export type MethodId =
  | "ideal"
  | "peng_robinson"
  | "srk"
  | "nrtl"
  | "uniquac"
  | "iapws95"
  | "helmholtz"
  | "epc_saft";
export type BackendId = MethodId | "coolprop" | "reaktoro";
export interface PackageSpec {
  version?: string;
  method: MethodId;
  components: string[];
  phases?: "VL" | "L" | "V";
  state?: "FTPx" | "FcTP" | "FpcTP" | "FPhx" | "PH" | "TPx";
  bounds?: {
    temperature?: [number, number, number];
    pressure?: [number, number, number];
    flow?: [number, number, number];
  };
  bips?: BipRecord[];
}
export interface BipRecord {
  pair: [string, string];
  kij?: number;
  alpha?: number;
  a_ij?: number;
  a_ji?: number;
  b_ij?: number;
  b_ji?: number;
}
export interface MethodInfo {
  id: BackendId;
  label: string;
  description: string;
  available: boolean;
  selectable: boolean;
  reason: string | null;
  phases: ("VL" | "L" | "V")[];
  states: string[];
  bip_fields: string[];
}
export interface SourceInfo {
  id: string;
  title: string;
  license: string;
  url: string;
}
export interface DatabankInfo {
  version: string;
  families: string[];
  methods: MethodInfo[];
  sources: SourceInfo[];
  helmholtz_fluids: { id: string; name: string }[];
}
export interface CompoundSummary {
  id: string;
  name: string;
  formula: string;
  cas: string;
  family: string;
  liquid_data: boolean;
  activity_data: boolean;
  helmholtz: boolean;
  epc_saft_data?: boolean;
}
export interface PropertySourceProvenance {
  id: string;
  title: string;
  fingerprint: string;
}
export interface PropertyProvenance {
  engine: string;
  sources?: PropertySourceProvenance[];
}
export type PropertyPackageWithProvenance = PropertyPackageInfo & {
  provenance?: PropertyProvenance | null;
};
export type PropertyCheckStatus = "agrees" | "differs" | "undecided";
export interface PropertyCheckItem {
  state: string;
  quantity: string;
  value: number | null;
  reference: number | null;
  units?: string | null;
  status: PropertyCheckStatus | string;
  message?: string | null;
}
export type PropertyDiagnosticsReport = DiagnosticsReport & {
  property_checks?: PropertyCheckItem[];
};
export interface PropertyValue {
  label: string;
  value: number | null;
  units: string;
  source: string;
  t_range: [number, number] | null;
  derived: boolean;
}
export interface CompoundDetail extends CompoundSummary {
  aliases: string[];
  properties: PropertyValue[];
}
export interface ValidationIssue {
  severity: "error" | "warning" | "info";
  code: string;
  message: string;
  components: string[];
}
export interface BipCell {
  value: number;
  origin: "databank" | "override" | "default";
}
export interface BipRow {
  pair: [string, string];
  source: string | null;
  cells: Record<string, BipCell>;
}
export interface ValidationResult {
  ok: boolean;
  spec: PackageSpec /* normalized, version filled */;
  type_id: string;
  config: { $databank: PackageSpec };
  issues: ValidationIssue[];
  gas_only: string[];
  bounds: {
    temperature: [number, number, number];
    pressure: [number, number, number];
    flow: [number, number, number];
  } | null;
  bips: BipRow[];
  methods: { id: MethodId; applicable: boolean; reason: string | null }[];
}
export interface CompoundsPage {
  total: number;
  items: CompoundSummary[];
}
export interface DatabankPackagesResponse {
  rev: number;
  packages: { name: string; spec: PackageSpec }[];
}

async function request<T>(
  path: string,
  signal?: AbortSignal,
  body?: unknown,
): Promise<T> {
  const res = await fetch("/api/databank/" + path, {
    signal,
    method: body ? "POST" : "GET",
    headers: {
      Authorization: "Bearer " + sessionToken(),
      ...(body ? { "Content-Type": "application/json" } : {}),
    },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`databank:${res.status}`);
  return res.json();
}
export const getInfo = (signal?: AbortSignal) =>
  request<DatabankInfo>("info", signal);
export function searchCompounds(
  {
    q = "",
    family = "",
    limit = 50,
    offset = 0,
  }: { q?: string; family?: string; limit?: number; offset?: number },
  signal?: AbortSignal,
) {
  return request<CompoundsPage>(
    "compounds?" +
      new URLSearchParams({
        q,
        family,
        limit: String(limit),
        offset: String(offset),
      }),
    signal,
  );
}
export const getCompound = (id: string, signal?: AbortSignal) =>
  request<CompoundDetail>("compounds/" + encodeURIComponent(id), signal);
export const listPackages = (signal?: AbortSignal) =>
  request<DatabankPackagesResponse>("packages", signal);
export const validatePackage = (spec: PackageSpec, signal?: AbortSignal) =>
  request<ValidationResult>("validate", signal, { spec });
