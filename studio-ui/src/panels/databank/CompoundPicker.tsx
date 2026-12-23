import { Fragment, useEffect, useState } from "react";
import {
  searchCompounds,
  type CompoundsPage,
  type DatabankInfo,
} from "../../api/databank";
import { label } from "../../utils/engineeringFormat";
import { CompoundDetails } from "./CompoundDetails";

async function fetchEpcSaftMatches(
  q: string,
  family: string,
  signal: AbortSignal,
): Promise<CompoundsPage> {
  const collected: CompoundsPage["items"] = [];
  let nextOffset = 0;
  const batchSize = 200;
  for (let pageIndex = 0; pageIndex < 20; pageIndex++) {
    const res = await searchCompounds(
      { q, family, limit: batchSize, offset: nextOffset },
      signal,
    );
    if (signal.aborted) return { total: 0, items: [] };
    collected.push(...res.items);
    if (res.items.length === 0 || collected.length >= res.total) break;
    nextOffset += res.items.length;
  }
  const matched = collected.filter((c) => c.epc_saft_data === true);
  return { total: matched.length, items: matched };
}

export function CompoundPicker({
  info,
  helmholtzOnly,
  epcSaft = false,
  nameOf,
  onResults,
  selected,
  onChange,
}: {
  info: DatabankInfo;
  helmholtzOnly: boolean;
  epcSaft?: boolean;
  nameOf: (id: string) => string;
  onResults: (items: CompoundsPage["items"]) => void;
  selected: string[];
  onChange: (ids: string[]) => void;
}) {
  const [q, setQuery] = useState(""),
    [family, setFamily] = useState(""),
    [offset, setOffset] = useState(0),
    [epcSaftOnly, setEpcSaftOnly] = useState(false);
  const [page, setPage] = useState<CompoundsPage | null>(),
    [open, setOpen] = useState("");
  const [prevEpcSaft, setPrevEpcSaft] = useState(epcSaft);
  if (prevEpcSaft !== epcSaft) {
    setPrevEpcSaft(epcSaft);
    setOffset(0);
    if (family === "reference") setFamily("");
  }
  const filterEpcSaft = Boolean(epcSaft && epcSaftOnly);
  const references =
    helmholtzOnly || (!filterEpcSaft && family === "reference");
  const query = q.trim().toLowerCase();
  const fluids = info.helmholtz_fluids.filter(
    ({ id, name }) =>
      id.toLowerCase().includes(query) || name.toLowerCase().includes(query),
  );
  const fetchOffset = filterEpcSaft ? 0 : offset;
  useEffect(() => {
    if (references) return;
    const c = new AbortController();
    setPage(undefined);
    const load = filterEpcSaft
      ? fetchEpcSaftMatches(q, family, c.signal)
      : searchCompounds({ q, family, limit: 50, offset: fetchOffset }, c.signal);
    load
      .then((p) => {
        if (c.signal.aborted) return;
        setPage(p);
        onResults(p.items);
      })
      .catch(() => {
        if (!c.signal.aborted) setPage(null);
      });
    return () => c.abort();
  }, [q, family, fetchOffset, references, filterEpcSaft, onResults]);
  const visiblePageItems = filterEpcSaft
    ? (page?.items.slice(offset, offset + 50) ?? [])
    : (page?.items ?? []);
  const items: (
    | CompoundsPage["items"][number]
    | DatabankInfo["helmholtz_fluids"][number]
  )[] = references
    ? fluids
    : [
        ...visiblePageItems,
        ...(!filterEpcSaft && !family && !offset && query
          ? fluids.filter((f) => !visiblePageItems.some((c) => c.id === f.id))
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
      {epcSaft && (
        <div className="db-row">
          <label className="db-check-filter">
            <input
              type="checkbox"
              checked={epcSaftOnly}
              onChange={(e) => {
                setEpcSaftOnly(e.target.checked);
                if (e.target.checked && family === "reference") setFamily("");
                setOffset(0);
              }}
            />
            <span>Only compounds with ePC-SAFT parameters</span>
          </label>
        </div>
      )}
      {!references && !page ? (
        <p>{page === null ? "Could not load compounds." : "Searching…"}</p>
      ) : !items.length ? (
        <p>
          {filterEpcSaft
            ? "No matching compounds with ePC-SAFT parameters."
            : "No matching compounds."}
        </p>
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
                          <div className="db-tags">
                            {!data ? (
                              <span className="db-tag">Reference fluid</span>
                            ) : !epcSaft ? (
                              <span className="db-tag">
                                {data.liquid_data ? "Liquid data" : "Gas only"}
                              </span>
                            ) : null}
                            {data &&
                              (data.epc_saft_data ? (
                                <span
                                  className="db-tag"
                                  data-coverage="epc-saft"
                                >
                                  ePC-SAFT
                                </span>
                              ) : epcSaft ? (
                                <span
                                  className="db-tag"
                                  data-coverage="missing"
                                >
                                  No ePC-SAFT
                                </span>
                              ) : null)}
                          </div>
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
              {offset + 1}–{offset + visiblePageItems.length} of {page.total}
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
