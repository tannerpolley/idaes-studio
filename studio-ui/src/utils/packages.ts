import type {
  CatalogEntry,
  JsonValue,
  StudioManifest,
} from "../api/contracts";

export type PropertyNeed = "none" | "single" | "sides" | "translator";

export interface PackageNeeds {
  property: PropertyNeed;
  reaction: boolean;
}

export interface SelectedPackages {
  property?: string | null;
  reaction?: string | null;
  outletProperty?: string | null;
}

const REACTION_UNITS = new Set([
  "CSTR",
  "PFR",
  "RPlug",
  "StoichiometricReactor",
  "EquilibriumReactor",
]);

const TWO_SIDE_HX_RE =
  /HeatExchanger(?:1D|NTU)?|PlateHeatExchanger|ShellAndTube|CrossFlow|Condenser|heat_exchanger/i;

export function packageNeeds(
  entry: Pick<CatalogEntry, "kind" | "name" | "type_id" | "config">,
): PackageNeeds {
  if (entry.kind === "property") {
    return { property: "none", reaction: false };
  }
  if (entry.kind === "reaction") {
    return { property: "single", reaction: false };
  }

  const typeName = entry.name || entry.type_id.split(/[:.]/).at(-1) || "";
  const rawOptions = entry.config?.options;
  const options = Array.isArray(rawOptions)
    ? rawOptions.filter((v): v is string => typeof v === "string")
    : [];
  const dryBuildError =
    typeof entry.config?.dry_build_error === "string"
      ? entry.config.dry_build_error
      : "";

  const reaction =
    REACTION_UNITS.has(typeName) ||
    options.includes("reaction_package") ||
    /build_reaction_block/i.test(dryBuildError);

  if (
    typeName === "Translator" ||
    (options.includes("inlet_property_package") &&
      options.includes("outlet_property_package"))
  ) {
    return { property: "translator", reaction };
  }

  if (options.includes("hot_side") && options.includes("cold_side")) {
    return { property: "sides", reaction };
  }

  if (
    options.length === 0 &&
    !/^Heater$/i.test(typeName) &&
    TWO_SIDE_HX_RE.test(`${entry.type_id} ${typeName}`)
  ) {
    return { property: "sides", reaction };
  }

  if (options.includes("property_package") || options.length === 0) {
    return { property: "single", reaction };
  }

  return { property: "none", reaction };
}

export function unitConfig(
  needs: PackageNeeds,
  packages: SelectedPackages,
): Record<string, JsonValue> {
  const ref = (name: string): JsonValue => ({ $ref: name });
  const config: Record<string, JsonValue> = {};

  if (needs.property === "single" && packages.property) {
    config.property_package = ref(packages.property);
  } else if (needs.property === "sides" && packages.property) {
    config.hot_side = { property_package: ref(packages.property) };
    config.cold_side = { property_package: ref(packages.property) };
  } else if (needs.property === "translator" && packages.property) {
    config.inlet_property_package = ref(packages.property);
    config.outlet_property_package = ref(
      packages.outletProperty || packages.property,
    );
  }

  if (needs.reaction && packages.reaction) {
    config.reaction_package = ref(packages.reaction);
  }

  return config;
}

export function defaultPropertyPackage(
  manifest: StudioManifest | null | undefined,
  topology: Record<string, JsonValue> | undefined,
  activePackage: string | null,
): string | null {
  const manifestPkgs = manifest?.property_packages ?? [];
  if (manifestPkgs.length > 0) {
    if (manifestPkgs.length === 1) return manifestPkgs[0].name;
    if (activePackage && manifestPkgs.some((p) => p.name === activePackage)) {
      return activePackage;
    }
    const sorted = [...manifestPkgs].sort(
      (a, b) => (b.used_by?.length ?? 0) - (a.used_by?.length ?? 0),
    );
    return sorted[0].name;
  }

  const raw = topology?.property_packages;
  if (raw && typeof raw === "object" && !Array.isArray(raw)) {
    const names = Object.keys(raw);
    if (names.length === 0) return null;
    if (names.length === 1) return names[0];
    if (activePackage && names.includes(activePackage)) return activePackage;
    return names[0];
  }

  return null;
}

function refFromConfig(config: unknown): string | null {
  if (!config || typeof config !== "object" || Array.isArray(config)) {
    return null;
  }
  const obj = config as Record<string, unknown>;
  const direct = obj.property_package;
  if (direct && typeof direct === "object" && !Array.isArray(direct)) {
    const target = (direct as Record<string, unknown>).$ref;
    if (typeof target === "string") return target;
  }
  const override = obj.$override;
  if (override && typeof override === "object" && !Array.isArray(override)) {
    return refFromConfig(override);
  }
  return null;
}

export function matchingReactionPackage(
  manifest: StudioManifest | null | undefined,
  topology: Record<string, JsonValue> | undefined,
  propertyPackage: string | null,
): string | null {
  const manifestRxns = manifest?.reaction_packages ?? [];
  if (manifestRxns.length > 0) {
    const matching = propertyPackage
      ? manifestRxns.filter((r) => r.property_package === propertyPackage)
      : manifestRxns;
    if (matching.length > 0) {
      const sorted = [...matching].sort(
        (a, b) => (b.used_by?.length ?? 0) - (a.used_by?.length ?? 0),
      );
      return sorted[0].name;
    }
    const unlinked = manifestRxns.filter((r) => !r.property_package);
    if (unlinked.length === 1) return unlinked[0].name;
    return null;
  }

  const raw = topology?.reaction_packages;
  if (raw && typeof raw === "object" && !Array.isArray(raw)) {
    const entries = Object.entries(raw);
    if (entries.length === 0) return null;
    if (propertyPackage) {
      for (const [name, block] of entries) {
        if (block && typeof block === "object" && !Array.isArray(block)) {
          const prop = refFromConfig((block as Record<string, unknown>).config);
          if (prop === propertyPackage) return name;
        }
      }
      const unannotated = entries.filter(([, block]) => {
        if (!block || typeof block !== "object" || Array.isArray(block))
          return true;
        return refFromConfig((block as Record<string, unknown>).config) == null;
      });
      if (unannotated.length === 1) return unannotated[0][0];
      return null;
    }
    return entries[0][0];
  }

  return null;
}

export function packageNeedsSummary(needs: PackageNeeds): string {
  if (needs.property !== "none" && needs.reaction) {
    return "Needs property and reaction packages";
  }
  if (needs.property !== "none") {
    return "Needs property package";
  }
  if (needs.reaction) {
    return "Needs reaction package";
  }
  return "";
}
