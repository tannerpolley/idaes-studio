import { useEffect, useState } from "react";
import { api } from "../api/http";
import type { CatalogEntry } from "../api/contracts";
import { patch, showError, useStudioStore } from "../state/studioStore";
import { iconFor } from "../canvas/icons";
import { graphOf } from "../canvas/graph";
import { paletteMime } from "../canvas/FlowsheetCanvas";

const kinds = {
  unit: "Unit models",
  property: "Property packages",
  reaction: "Reaction packages",
} as const;
export default function PalettePanel() {
  const [query, search] = useState(""),
    [items, set] = useState<CatalogEntry[]>([]);
  const { projection, activeJob, staleWhileRunning, paretoPreviewSnapshot } =
    useStudioStore();
  const locked = !!(activeJob || staleWhileRunning || paretoPreviewSnapshot);
  useEffect(() => {
    let valid = true;
    const id = setTimeout(
      () =>
        api
          .catalog({ query, limit: 500 })
          .then((r) => {
            if (valid) set(r.entries);
          })
          .catch(showError),
      120,
    );
    return () => {
      valid = false;
      clearTimeout(id);
    };
  }, [query]);
  function add({ kind, type_id, name }: CatalogEntry) {
    const used =
      kind === "unit"
        ? graphOf(projection).units.map((u) => u.name)
        : Object.keys(projection?.topology?.[kind + "_packages"] ?? {});
    const base = name.replace(/\W/g, "_");
    let i = 1;
    while (used.includes(base + i)) i++;
    void patch({
      op:
        kind === "unit"
          ? "add_unit"
          : kind === "property"
            ? "add_property_package"
            : "add_reaction_package",
      type_id,
      name: base + i,
    }).catch(showError);
  }
  return (
    <div className="sp">
      <input
        type="search"
        placeholder="Search catalog"
        aria-label="Search catalog"
        value={query}
        onChange={(e) => search(e.target.value)}
      />
      {Object.entries(kinds).map(([kind, title]) => {
        const group = items.filter((item) => item.kind === kind);
        return (
          group.length > 0 && (
            <div key={kind}>
              <h3>
                {title} · {group.length}
              </h3>
              {group.map((item) => (
                <button
                  key={item.type_id}
                  className="catalog-item"
                  title={item.description || item.type_id}
                  disabled={locked}
                  onClick={() => add(item)}
                  draggable={kind === "unit" && !locked}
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
                  {item.name}
                </button>
              ))}
            </div>
          )
        );
      })}
      {!items.length && <p>No matching models</p>}
    </div>
  );
}
