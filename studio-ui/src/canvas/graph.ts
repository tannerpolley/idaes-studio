import type { UnitSystem } from "../utils/unitSystem";
import { measurement } from "../utils/engineeringFormat";
import type {
  EnergyStreamInfo,
  DmPartitionSummary,
  ModelProjection,
  StreamInfo,
  StudioManifest,
  UnitDiagnosticOverlay,
} from "../api/contracts";
export type Side = "left" | "right" | "top" | "bottom";
export type Port = { name: string; side: Side; role: "inlet" | "outlet" };
export function dmMembers(dm?: DmPartitionSummary | null) {
  return {
    uc: new Set(dm?.underconstrained?.flatMap((b) => b.variables ?? [])),
    oc: new Set(dm?.overconstrained?.flatMap((b) => b.equations ?? [])),
  };
}
export type Unit = {
  name: string;
  type_id: string;
  icon?: string;
  ports: Port[];
  origin?: string;
  source?: string;
  kpis?: Record<string, string | number | null>;
  overlay?: UnitDiagnosticOverlay;
  members?: ReturnType<typeof dmMembers>;
  client?: string;
  converged?: boolean;
  connected?: string[];
  /** Ports joined by a transfer that model code makes. */
  transferred?: string[];
  power?: boolean;
  /** Ports a stream being dragged could end on. Unset when none is. */
  targets?: string[];
};
export type Arc = {
  name: string;
  source: string;
  destination: string;
  recycle?: boolean;
  stream?: StreamInfo;
  overlay?: UnitDiagnosticOverlay;
};
export type Graph = { units: Unit[]; arcs: Arc[] };
export const width = 116,
  height = 112;
export function offset(ports: Port[], port: Port) {
  const group = ports.filter((p) => p.side === port.side);
  return (group.indexOf(port) + 1) / (group.length + 1);
}
export function endpoint(path: string) {
  const parts = path.split(".");
  if (parts[0] === "fs" && parts.length > 2) parts.shift();
  return [parts.shift()!, parts.join(".")];
}
export type Transfer = {
  name: string;
  source: string;
  destination: string;
  note?: string;
};
/**
 * Material that model code hands from one unit to another without a stream.
 * Projects declare it with their canvas settings; anything malformed is skipped.
 */
export function transfersOf(canvas: unknown, graph: Graph): Transfer[] {
  const declared = (canvas as { transfers?: unknown } | null | undefined)
    ?.transfers;
  if (!Array.isArray(declared)) return [];
  function port(path: unknown, role: Port["role"]) {
    if (typeof path !== "string") return null;
    const [id, name] = endpoint(path);
    return graph.units.some(
      (u) =>
        u.name === id &&
        u.ports.some((p) => p.name === name && p.role === role),
    )
      ? id + "." + name
      : null;
  }
  const transfers = new Map<string, Transfer>();
  for (const item of declared) {
    const source = port(item?.source, "outlet"),
      destination = port(item?.destination, "inlet");
    if (!source || !destination) continue;
    const name = "transfer__" + source + "__" + destination;
    if (transfers.has(name)) continue;
    const note = typeof item.note === "string" ? item.note.trim() : "";
    transfers.set(name, { name, source, destination, ...(note && { note }) });
  }
  return [...transfers.values()];
}
// S0 deliberately leaves topology open. Accept keyed workspace maps and projection lists.
function entries<T extends { name: string }>(value: unknown): T[] {
  if (Array.isArray(value))
    return value.map((v) => (typeof v === "string" ? { name: v } : { ...v }));
  return Object.entries(value ?? {}).map(
    ([name, v]) => ({ name, ...(typeof v === "object" ? v : {}) }) as T,
  );
}
export function graphOf(
  model: ModelProjection | null,
  system?: UnitSystem,
  equipment?: StudioManifest["units"],
): Graph {
  const topology = model?.topology;
  const units = entries<Unit>(topology?.units).map((u) => ({
    ...u,
    type_id: u.type_id ?? "Custom",
    ports: entries<Port>(u.ports).map((p) => {
      const role =
        p.role ??
        // Names such as "recycle" do not say which way a port faces.
        equipment
          ?.find((e) => e.name === u.name)
          ?.ports?.find((known) => known.name === p.name)?.direction ??
        (/inlet|feed|in\d*$/i.test(p.name) ? "inlet" : "outlet");
      return {
        ...p,
        role,
        side:
          p.side ??
          (role === "inlet"
            ? "left"
            : /vap(or)?_?outlet/i.test(p.name)
              ? "top"
              : /liq(uid)?_?outlet/i.test(p.name)
                ? "bottom"
                : "right"),
      };
    }),
  }));
  const streams = model?.streams ?? [];
  const arcs = entries<Arc>(
    topology?.arcs ?? streams.filter((s) => s.source !== s.destination),
  );
  for (const arc of arcs) {
    arc.stream = streams.find(
      (s) => s.name === arc.name || s.name === "fs." + arc.name,
    );
    for (const role of ["inlet", "outlet"] as const) {
      const [id, name] = endpoint(
        role === "inlet" ? arc.destination : arc.source,
      );
      const u = units.find((u) => u.name === id);
      if (u && name) {
        const port = u.ports.find((p) => p.name === name);
        if (!port)
          u.ports.push({
            name,
            role,
            side: role === "inlet" ? "left" : "right",
          });
        else if (port.role !== role) {
          port.role = role;
          port.side = role === "inlet" ? "left" : "right";
        }
      }
    }
  }
  for (const unit of units) {
    if (unit.kpis) continue;
    const stream =
      arcs.find((a) => a.stream && endpoint(a.source)[0] === unit.name)
        ?.stream ??
      arcs.find((a) => a.stream && endpoint(a.destination)[0] === unit.name)
        ?.stream;
    if (!stream) continue;
    const kpis: NonNullable<Unit["kpis"]> = {};
    for (const [key, label] of [
      ["temperature", "T"],
      ["pressure", "P"],
      ["flow_mol", "F"],
    ]) {
      const value = stream.values?.[key];
      if (value == null) continue;
      kpis[label] = measurement(value, stream.units?.[key], system);
    }
    unit.kpis = kpis;
  }
  return { units, arcs };
}

export function energyKey(e: EnergyStreamInfo) {
  return ("energy__" + e.unit + "__" + e.id.replace(e.unit + ".", "")).replace(
    /\W/g,
    "_",
  );
}
export function energyName(e: EnergyStreamInfo) {
  return e.kind === "heat" ? "Heat Duty" : "Shaft Work";
}
