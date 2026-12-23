import { useEffect, useRef, useState } from "react";
import { api } from "../api/http";
import type { CatalogEntry, StudioManifest } from "../api/contracts";
import {
  isLocked,
  setActivePackage,
  setStudio,
  showError,
  useStudioStore,
} from "../state/studioStore";
import { addCatalogItem } from "../state/build";
import { iconFor } from "../canvas/icons";
import { paletteMime } from "../canvas/FlowsheetCanvas";
import { catalogName, groupCatalog } from "../utils/catalogNames";
import { label, packageLabel } from "../utils/engineeringFormat";
import {
  defaultPropertyPackage,
  matchingReactionPackage,
  packageNeeds,
  packageNeedsSummary,
} from "../utils/packages";
import "./palette.css";

function packageNames(
  manifest: StudioManifest | null,
  topology: Parameters<typeof defaultPropertyPackage>[1],
) {
  const listed = manifest?.property_packages?.map((p) => p.name) ?? [];
  return listed.length
    ? listed
    : Object.keys(topology?.property_packages ?? {});
}

// Catalog descriptions are docstring fragments, so they are left out.
function tooltip(item: CatalogEntry) {
  const ports = item.ports?.length
    ? "Ports: " + item.ports.map(label).join(", ")
    : "";
  return [
    catalogName(item.type_id),
    ports,
    packageNeedsSummary(packageNeeds(item)),
  ]
    .filter(Boolean)
    .join("\n");
}

export default function PalettePanel() {
  const [query, search] = useState("");
  const [items, set] = useState<CatalogEntry[] | null>(null);
  const [adding, setAdding] = useState<string | null>(null);
  const hovered = useRef<number>(undefined);
  const asked = useRef(new Set<string>());
  const groups = groupCatalog(items ?? [], query);
  const { projection, manifest, activePackage } = useStudioStore();
  const locked = useStudioStore(isLocked);
  const topology = projection?.topology;
  const packages = packageNames(manifest, topology);
  const property = defaultPropertyPackage(manifest, topology, activePackage);
  const missing = !!projection && !property;
  const reaction = matchingReactionPackage(manifest, topology, property);
  useEffect(() => {
    let valid = true;
    api
      .catalog({ limit: 500 })
      .then((r) => {
        if (valid) set(r.entries);
      })
      .catch((error) => {
        if (valid) set([]);
        showError(error);
      });
    return () => {
      valid = false;
      clearTimeout(hovered.current);
    };
  }, []);
  async function add(item: CatalogEntry) {
    if (adding) return;
    setAdding(item.type_id);
    try {
      await addCatalogItem(item);
    } catch (error) {
      showError(error);
    } finally {
      setAdding(null);
    }
  }
  // The list omits ports. Ask for them once someone rests on an item.
  function describe({ kind, type_id }: CatalogEntry) {
    clearTimeout(hovered.current);
    if (kind !== "unit" || locked || asked.current.has(type_id)) return;
    hovered.current = window.setTimeout(() => {
      asked.current.add(type_id);
      api
        .catalog({ query: type_id, kind: "unit", detail: "full", limit: 5 })
        .then((r) => {
          const full = r.entries.find((e) => e.type_id === type_id);
          if (full)
            set(
              (all) =>
                all && all.map((e) => (e.type_id === type_id ? full : e)),
            );
        })
        // The tooltip still names the item and its packages.
        .catch(() => {});
    }, 350);
  }
  return (
    <div className="sp equipment-palette">
      <div className="palette-head">
        <input
          type="search"
          data-palette-search
          placeholder="Search catalog"
          aria-label="Search catalog"
          value={query}
          onChange={(e) => search(e.target.value)}
        />
        {!missing && !!packages.length && (
          <label>
            Property package
            <select
              value={property ?? ""}
              onChange={(e) => setActivePackage(e.target.value)}
            >
              {packages.map((name) => (
                <option key={name} value={name}>
                  {packageLabel(name)}
                </option>
              ))}
            </select>
          </label>
        )}
        {missing && (
          <div className="palette-missing">
            <p id="palette-missing">
              Add a property package to place equipment
            </p>
            <button
              onClick={() =>
                setStudio({ activeCenterTab: "Compounds & Thermodynamics" })
              }
            >
              Compounds &amp; Thermodynamics
            </button>
          </div>
        )}
      </div>
      {groups.map(([title, group]) => (
        <details
          className="catalog-group"
          key={title + query.trim()}
          open={
            !!query.trim() ||
            title === "Streams & Terminals" ||
            title === "Mixers & Splitters"
          }
        >
          <summary>
            <span>{group.length}</span>
            {title}
          </summary>
          {group.map((item) => {
            const blocked = missing && item.kind !== "property";
            const needsReaction =
              !blocked &&
              item.kind === "unit" &&
              packageNeeds(item).reaction &&
              !reaction;
            return (
              <button
                key={item.type_id}
                className="catalog-item"
                title={tooltip(item)}
                aria-describedby={blocked ? "palette-missing" : undefined}
                aria-busy={adding === item.type_id || undefined}
                disabled={locked || blocked}
                onClick={() => void add(item)}
                onPointerMove={() => describe(item)}
                onPointerLeave={() => clearTimeout(hovered.current)}
                onFocus={() => describe(item)}
                draggable={item.kind === "unit" && !locked && !blocked}
                onDragStart={(e) =>
                  e.dataTransfer.setData(paletteMime, item.type_id)
                }
              >
                <span
                  aria-hidden
                  dangerouslySetInnerHTML={{
                    __html: iconFor(item.icon || item.name),
                  }}
                />
                <span>
                  {catalogName(item.type_id)}
                  {needsReaction && <small>Needs a reaction package</small>}
                </span>
              </button>
            );
          })}
        </details>
      ))}
      {!groups.length && (
        <p>{items ? "No matching models" : "Loading equipment…"}</p>
      )}
    </div>
  );
}
