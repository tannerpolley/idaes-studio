import { useEffect, useState } from "react";
import { api } from "../api/http";
import type { CatalogEntry } from "../api/contracts";
import { patch, showError, useStudioStore } from "../state/studioStore";
import { iconFor } from "../canvas/icons";
import { graphOf } from "../canvas/graph";
import { paletteMime } from "../canvas/FlowsheetCanvas";

import { catalogName, groupCatalog } from "../utils/catalogNames";
export default function PalettePanel() {
  const [query, search] = useState(""),
    [items, set] = useState<CatalogEntry[]>([]);
  const groups = groupCatalog(items, query);
  const { projection, activeJob, staleWhileRunning, paretoPreviewSnapshot } =
    useStudioStore();
  const locked = !!(activeJob || staleWhileRunning || paretoPreviewSnapshot);
  useEffect(() => {
    let valid = true;
    api
      .catalog({ limit: 500 })
      .then((r) => {
        if (valid) set(r.entries);
      })
      .catch(showError);
    return () => {
      valid = false;
    };
  }, []);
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
    <div className="sp equipment-palette">
      <input
        type="search"
        placeholder="Search catalog"
        aria-label="Search catalog"
        value={query}
        onChange={(e) => search(e.target.value)}
      />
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
          {group.map((item) => (
            <button
              key={item.type_id}
              className="catalog-item"
              title={catalogName(item.type_id)}
              disabled={locked}
              onClick={() => add(item)}
              draggable={item.kind === "unit" && !locked}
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
              {catalogName(item.type_id)}
            </button>
          ))}
        </details>
      ))}
      {!groups.length && <p>No matching models</p>}
    </div>
  );
}
