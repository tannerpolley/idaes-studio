import { Fragment, useEffect, useState } from "react";
import {
  searchCompounds,
  type CompoundsPage,
  type DatabankInfo,
} from "../../api/databank";
import { label } from "../../utils/engineeringFormat";
import { CompoundDetails } from "./CompoundDetails";
export function CompoundPicker({
  info,
  helmholtzOnly,
  nameOf,
  onResults,
  selected,
  onChange,
}: {
  info: DatabankInfo;
  helmholtzOnly: boolean;
  nameOf: (id: string) => string;
  onResults: (items: CompoundsPage["items"]) => void;
  selected: string[];
  onChange: (ids: string[]) => void;
}) {
  const [q, setQuery] = useState(""),
    [family, setFamily] = useState(""),
    [offset, setOffset] = useState(0);
  const [page, setPage] = useState<CompoundsPage | null>(),
    [open, setOpen] = useState("");
  const references = helmholtzOnly || family === "reference";
  const query = q.trim().toLowerCase();
  const fluids = info.helmholtz_fluids.filter(
    ({ id, name }) =>
      id.toLowerCase().includes(query) || name.toLowerCase().includes(query),
  );
  useEffect(() => {
    if (references) return;
    const c = new AbortController();
    setPage(undefined);
    searchCompounds({ q, family, limit: 50, offset }, c.signal)
      .then((p) => {
        if (c.signal.aborted) return;
        setPage(p);
        onResults(p.items);
      })
      .catch(() => {
        if (!c.signal.aborted) setPage(null);
      });
    return () => c.abort();
  }, [q, family, offset, references, onResults]);
  const items: (
    CompoundsPage["items"][number] | DatabankInfo["helmholtz_fluids"][number]
  )[] = references
    ? fluids
    : [
        ...(page?.items ?? []),
        ...(!family && !offset && query
          ? fluids.filter((f) => !page?.items.some((c) => c.id === f.id))
          : []),
      ];
  const remove = (id: string) => onChange(selected.filter((s) => s !== id));
  return (
    <>
      <h3>Compounds · {selected.length} selected</h3>
      <div className="db-row">
        {selected.map((id) => (
          <button
            key={id}
            aria-label={"Remove " + nameOf(id)}
            onClick={() => remove(id)}
          >
            {nameOf(id)} ×
          </button>
        ))}
      </div>
      <div className="db-row">
        <label>
          Search compounds
          <input
            type="search"
            placeholder={
              references
                ? "Reference fluid name"
                : "Name, formula or CAS number"
            }
            value={q}
            onChange={(e) => {
              setQuery(e.target.value);
              setOffset(0);
            }}
          />
        </label>
        <label>
          Family
          <select
            disabled={helmholtzOnly}
            value={references ? "reference" : family}
            onChange={(e) => {
              setFamily(e.target.value);
              setOffset(0);
            }}
          >
            <option value="">All families</option>
            <option value="reference">Reference fluids</option>
            {info.families.map((f) => (
              <option key={f} value={f}>
                {label(f)}
              </option>
            ))}
          </select>
        </label>
      </div>
      {!references && !page ? (
        <p>{page === null ? "Could not load compounds." : "Searching…"}</p>
      ) : !items.length ? (
        <p>No matching compounds.</p>
      ) : (
        <>
          <div className="db-scroll db-results">
            <table>
              <thead>
                <tr>
                  <th>Compound</th>
                  <th>Formula</th>
                  <th>CAS number</th>
                  <th>Coverage</th>
                  <th>Selection</th>
                </tr>
              </thead>
              <tbody>
                {items.map((c) => {
                  const active = selected.includes(c.id);
                  const data = "formula" in c ? c : undefined;
                  return (
                    <Fragment key={c.id}>
                      <tr>
                        <th>
                          {data ? (
                            <button
                              aria-expanded={open === c.id}
                              onClick={() => setOpen(open === c.id ? "" : c.id)}
                            >
                              {open === c.id ? "▾" : "▸"} {c.name}
                            </button>
                          ) : (
                            c.name
                          )}
                        </th>
                        <td>{data?.formula ?? "—"}</td>
                        <td>{data?.cas ?? "—"}</td>
                        <td>
                          <span className="db-tag">
                            {!data
                              ? "Reference fluid"
                              : data.liquid_data
                                ? "Liquid data"
                                : "Gas only"}
                          </span>
                        </td>
                        <td>
                          <button
                            onClick={() =>
                              active
                                ? remove(c.id)
                                : onChange([...selected, c.id])
                            }
                          >
                            {active ? "Remove" : "Add"}
                          </button>
                        </td>
                      </tr>
                      {data && open === c.id && (
                        <tr>
                          <td colSpan={5}>
                            <CompoundDetails id={c.id} sources={info.sources} />
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
          {!references && page && page.total > 50 && (
            <div className="db-row">
              <button disabled={!offset} onClick={() => setOffset(offset - 50)}>
                Previous
              </button>
              {offset + 1}–{offset + page.items.length} of {page.total}
              <button
                disabled={offset + 50 >= page.total}
                onClick={() => setOffset(offset + 50)}
              >
                Next
              </button>
            </div>
          )}
        </>
      )}
    </>
  );
}
