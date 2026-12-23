import type {
  CatalogEntry,
  FlowsheetOp,
  JsonValue,
  PatchResult,
} from "../api/contracts";
import { api, sessionToken } from "../api/http";
import { endpoint, energyKey, graphOf } from "../canvas/graph";
import {
  defaultPropertyPackage,
  matchingReactionPackage,
  packageNeeds,
  unitConfig,
} from "../utils/packages";
import { patch, setStudio, useStudioStore } from "./studioStore";

export interface CanvasLayoutInput {
  positions: Record<string, { x: number; y: number }>;
  stream_routes?: Record<string, { x: number; y: number }[]>;
}

export interface DeleteSelection {
  units?: readonly string[];
  arcs?: readonly string[];
}

const detailCache = new Map<string, CatalogEntry>();

export function clearCatalogDetailCache() {
  detailCache.clear();
}

async function resolveCatalogDetail(
  entry: Pick<CatalogEntry, "type_id" | "kind" | "name" | "config">,
): Promise<Pick<CatalogEntry, "type_id" | "kind" | "name" | "config">> {
  if (entry.kind !== "unit") return entry;
  if (
    entry.config &&
    (Array.isArray(entry.config.options) ||
      typeof entry.config.dry_build_error === "string")
  ) {
    return entry;
  }
  const cached = detailCache.get(entry.type_id);
  if (cached) return cached;
  try {
    const result = await api.catalog({
      query: entry.type_id,
      kind: "unit",
      detail: "full",
      limit: 5,
    });
    const exact =
      result.entries.find((e) => e.type_id === entry.type_id) ??
      result.entries[0];
    if (exact) {
      detailCache.set(entry.type_id, exact);
      return exact;
    }
  } catch {
    // Fall back to summary entry if detail fetch fails.
  }
  return entry;
}

function collectPackageNames(
  manifestList: readonly { name: string }[] | undefined,
  topologyObj: unknown,
): string[] {
  const names = new Set<string>();
  for (const item of manifestList ?? []) {
    if (item.name) names.add(item.name);
  }
  if (
    topologyObj &&
    typeof topologyObj === "object" &&
    !Array.isArray(topologyObj)
  ) {
    for (const key of Object.keys(topologyObj)) {
      names.add(key);
    }
  }
  return [...names];
}

function nextUniqueName(base: string, used: readonly string[]): string {
  const clean = base.replace(/\W/g, "_") || "Unit";
  let i = 1;
  while (used.includes(clean + i)) i++;
  return clean + i;
}

export async function addCatalogItem(
  entry: Pick<CatalogEntry, "type_id"> &
    Partial<Pick<CatalogEntry, "kind" | "name" | "config">>,
  at?: { x: number; y: number },
  layout?: CanvasLayoutInput,
): Promise<string> {
  const kind = entry.kind ?? "unit";
  const baseName =
    entry.name || entry.type_id.split(/[:.]/).at(-1) || "Unit";
  const state = useStudioStore.getState();

  if (kind === "property") {
    const used = collectPackageNames(
      state.manifest?.property_packages,
      state.projection?.topology?.property_packages,
    );
    const name = nextUniqueName(baseName, used);
    await patch({
      op: "add_property_package",
      name,
      type_id: entry.type_id,
    });
    if (!state.activePackage) {
      setStudio({ activePackage: name });
    }
    return name;
  }

  const property = defaultPropertyPackage(
    state.manifest,
    state.projection?.topology,
    state.activePackage,
  );

  if (kind === "reaction") {
    if (!property) {
      throw new Error("Add a property package before adding a reaction package");
    }
    const used = collectPackageNames(
      state.manifest?.reaction_packages,
      state.projection?.topology?.reaction_packages,
    );
    const name = nextUniqueName(baseName, used);
    await patch({
      op: "add_reaction_package",
      name,
      type_id: entry.type_id,
      config: { property_package: { $ref: property } },
    });
    return name;
  }

  const detailed = await resolveCatalogDetail({
    type_id: entry.type_id,
    kind: "unit",
    name: baseName,
    config: entry.config,
  });
  const needs = packageNeeds(detailed);
  if (needs.property !== "none" && !property) {
    throw new Error("Add a property package to place equipment");
  }
  const reaction = needs.reaction
    ? matchingReactionPackage(
        state.manifest,
        state.projection?.topology,
        property,
      )
    : null;
  if (needs.reaction && !reaction) {
    throw new Error(
      "Add a matching reaction package before placing this reactor",
    );
  }

  const config = unitConfig(needs, { property, reaction });
  const latest = useStudioStore.getState();
  const used = graphOf(latest.projection).units.map((u) => u.name);
  const name = nextUniqueName(baseName, used);

  const ops: [FlowsheetOp, ...FlowsheetOp[]] = [
    {
      op: "add_unit",
      name,
      type_id: entry.type_id,
      ...(Object.keys(config).length ? { config } : {}),
    },
  ];
  if (at) {
    const nextLayout: Record<string, JsonValue> = {
      ...(layout?.positions ?? {}),
      [name]: { x: at.x, y: at.y },
      ...(layout?.stream_routes ? { stream_routes: layout.stream_routes } : {}),
    };
    ops.push({ op: "update_canvas_layout", layout: nextLayout });
  }

  await patch(...ops);
  setStudio({ selectedUnitId: name });
  return name;
}

function unquoteYamlScalar(raw: string): string {
  const trimmed = raw.trim();
  if (trimmed.length >= 2 && trimmed.startsWith("'") && trimmed.endsWith("'")) {
    return trimmed.slice(1, -1).replace(/''/g, "'");
  }
  if (trimmed.length >= 2 && trimmed.startsWith('"') && trimmed.endsWith('"')) {
    return trimmed.slice(1, -1).replace(/\\"/g, '"').replace(/\\\\/g, "\\");
  }
  return trimmed;
}

function extractYamlValueToken(rest: string): string {
  const s = rest.trimStart();
  if (!s) return "";
  if (s[0] === "'" || s[0] === '"') {
    const quote = s[0];
    let i = 1;
    while (i < s.length) {
      if (quote === "'" && s[i] === "'" && s[i + 1] === "'") {
        i += 2;
        continue;
      }
      if (quote === '"' && s[i] === "\\" && i + 1 < s.length) {
        i += 2;
        continue;
      }
      if (s[i] === quote) return s.slice(0, i + 1);
      i++;
    }
    return s;
  }
  let end = s.length;
  let bracketDepth = 0;
  for (let i = 0; i < s.length; i++) {
    const ch = s[i];
    if (ch === "[") bracketDepth++;
    else if (ch === "]" && bracketDepth > 0) bracketDepth--;
    else if (bracketDepth === 0 && (ch === "," || ch === "}" || ch === "#")) {
      end = i;
      break;
    }
  }
  return s.slice(0, end).trim();
}

export function parseSpecTargetsFromYaml(yamlText: string): string[] {
  const lines = yamlText.split(/\r?\n/);
  let inSpecs = false;
  const anchors = new Map<string, string>();
  const targets: string[] = [];
  const seenKeys = new Set<string>();

  for (const line of lines) {
    if (!inSpecs) {
      const head = line.match(/^specs\s*:(.*)$/);
      if (head) {
        if (head[1].trim() === "[]") return [];
        inSpecs = true;
      }
      continue;
    }
    if (/^[A-Za-z_][\w-]*\s*:/.test(line)) break;
    if (/^\s*(?:#.*)?$/.test(line)) continue;

    const targetMatch = line.match(/(?:^|[\s,{])target\s*:\s*(.+)$/);
    if (!targetMatch) continue;

    let rhs = targetMatch[1].trimStart();
    let anchorName: string | null = null;
    const anchorMatch = rhs.match(/^&([A-Za-z0-9_-]+)\s+([\s\S]+)$/);
    if (anchorMatch) {
      anchorName = anchorMatch[1];
      rhs = anchorMatch[2];
    }

    let resolved: string | undefined;
    const aliasMatch = rhs.match(/^\*([A-Za-z0-9_-]+)/);
    if (aliasMatch) {
      resolved = anchors.get(aliasMatch[1]);
    } else {
      const token = extractYamlValueToken(rhs);
      if (token) {
        resolved = unquoteYamlScalar(token);
        if (anchorName) anchors.set(anchorName, resolved);
      }
    }

    if (resolved) {
      const key = resolved.replace(/^fs\./, "");
      if (!seenKeys.has(key)) {
        seenKeys.add(key);
        targets.push(resolved);
      }
    }
  }

  return targets;
}

async function readSavedSpecTargets(): Promise<string[]> {
  try {
    const response = await fetch("/api/files?path=flowsheet.yaml", {
      headers: { Authorization: "Bearer " + sessionToken() },
    });
    if (!response.ok) return [];
    const contentType = response.headers.get("content-type") ?? "";
    const text = contentType.includes("json")
      ? String((await response.json())?.content ?? "")
      : await response.text();
    return parseSpecTargetsFromYaml(text);
  } catch {
    return [];
  }
}

function ownerOfTarget(target: string): string {
  const stripped = target.replace(/^fs\./, "");
  const match = stripped.match(/^([^.[\s]+)/);
  return match ? match[1] : "";
}

export async function deleteItems(
  items: DeleteSelection,
  layout?: CanvasLayoutInput,
): Promise<PatchResult | undefined> {
  const unitList = [...new Set(items.units ?? [])];
  const unitSet = new Set(unitList);
  const state = useStudioStore.getState();
  const graph = graphOf(state.projection);

  const arcSet = new Set(items.arcs ?? []);
  for (const arc of graph.arcs) {
    const [srcUnit] = endpoint(arc.source);
    const [dstUnit] = endpoint(arc.destination);
    if (unitSet.has(srcUnit) || unitSet.has(dstUnit)) {
      arcSet.add(arc.name);
    }
  }

  if (unitSet.size === 0 && arcSet.size === 0) return undefined;

  const belongs = (target: string) => {
    const owner = ownerOfTarget(target);
    return unitSet.has(owner) || arcSet.has(owner);
  };

  const savedSpecTargets =
    unitSet.size > 0 ? await readSavedSpecTargets() : [];
  const matchingSpecs = savedSpecTargets.filter(belongs);

  const opt = state.projection?.topology?.optimization as
    | { decisions?: unknown; inequalities?: unknown }
    | undefined;

  const decisionSeen = new Set<string>();
  const matchingDecisions: string[] = [];
  if (Array.isArray(opt?.decisions)) {
    for (const d of opt.decisions) {
      if (typeof d === "string" && belongs(d)) {
        const key = d.replace(/^fs\./, "");
        if (!decisionSeen.has(key)) {
          decisionSeen.add(key);
          matchingDecisions.push(d);
        }
      }
    }
  }

  const ineqSeen = new Set<string>();
  const matchingInequalities: string[] = [];
  if (Array.isArray(opt?.inequalities)) {
    for (const item of opt.inequalities) {
      if (
        item &&
        typeof item === "object" &&
        !Array.isArray(item) &&
        typeof (item as Record<string, unknown>).name === "string" &&
        typeof (item as Record<string, unknown>).target === "string"
      ) {
        const rec = item as { name: string; target: string };
        if (belongs(rec.target) && !ineqSeen.has(rec.name)) {
          ineqSeen.add(rec.name);
          matchingInequalities.push(rec.name);
        }
      }
    }
  }

  const ops: FlowsheetOp[] = [
    ...matchingSpecs.map((target): FlowsheetOp => ({ op: "remove_spec", target })),
    ...matchingDecisions.map(
      (target): FlowsheetOp => ({ op: "remove_decision", target }),
    ),
    ...matchingInequalities.map(
      (name): FlowsheetOp => ({ op: "remove_inequality", name }),
    ),
    ...Array.from(arcSet, (name): FlowsheetOp => ({ op: "remove_arc", name })),
    ...unitList.map((name): FlowsheetOp => ({ op: "remove_unit", name })),
  ];

  if (layout) {
    const removedLayoutKeys = new Set<string>(unitList);
    for (const u of state.manifest?.units ?? []) {
      if (unitSet.has(u.name)) {
        for (const e of u.energy ?? []) {
          removedLayoutKeys.add(energyKey(e));
        }
      }
    }
    const positions = Object.fromEntries(
      Object.entries(layout.positions).filter(
        ([id]) => !removedLayoutKeys.has(id),
      ),
    );
    const stream_routes = Object.fromEntries(
      Object.entries(layout.stream_routes ?? {}).filter(
        ([id]) => !arcSet.has(id),
      ),
    );
    ops.push({
      op: "update_canvas_layout",
      layout: { ...positions, stream_routes },
    });
  }

  const [first, ...rest] = ops;
  if (!first) return undefined;

  let result: PatchResult;
  try {
    result = await patch(first, ...rest);
  } catch (err) {
    if (unitList.length > 0) {
      const wrapped = new Error(
        err instanceof Error ? err.message : String(err),
      ) as Error & { code?: string; removedUnits?: string[] };
      if (
        err &&
        typeof err === "object" &&
        "code" in err &&
        typeof (err as Record<string, unknown>).code === "string"
      ) {
        wrapped.code = (err as Record<string, unknown>).code as string;
      }
      wrapped.removedUnits = unitList;
      throw wrapped;
    }
    throw err;
  }

  setStudio((cur) => {
    const updates: Partial<typeof cur> = {};
    if (cur.selectedUnitId && unitSet.has(cur.selectedUnitId)) {
      updates.selectedUnitId = null;
    }
    if (cur.selectedArcId && arcSet.has(cur.selectedArcId)) {
      updates.selectedArcId = null;
    }
    if (
      cur.multiSelection &&
      (cur.multiSelection.units.some((u) => unitSet.has(u)) ||
        cur.multiSelection.arcs.some((a) => arcSet.has(a)))
    ) {
      updates.multiSelection = null;
    }
    return updates;
  });

  return result;
}
