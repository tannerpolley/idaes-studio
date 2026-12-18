import { Fragment, useEffect, useState } from "react";
import {
  searchCompounds,
  type CompoundsPage,
  type DatabankInfo,
} from "../../api/databank";
import { componentLabel, label } from "../../utils/engineeringFormat";
import { CompoundDetails } from "./CompoundDetails";
export function CompoundPicker({
  info,
  selected,
  onChange,
}: {
  info: DatabankInfo;
  selected: string[];
  onChange: (ids: string[]) => void;
}) {
  const [q, setQuery] = useState(""),
    [family, setFamily] = useState(""),
    [offset, setOffset] = useState(0);
  const [page, setPage] = useState<CompoundsPage | null>(),
    [open, setOpen] = useState("");
  useEffect(() => {
    const c = new AbortController();
    setPage(undefined);
    searchCompounds({ q, family, limit: 50, offset }, c.signal)
      .then((p) => {
        if (!c.signal.aborted) setPage(p);
      })
      .catch(() => {
        if (!c.signal.aborted) setPage(null);
      });
    return () => c.abort();
  }, [q, family, offset]);
  const remove = (id: string) => onChange(selected.filter((s) => s !== id));
  return (
    <>
      <h3>Compounds · {selected.length} selected</h3>
      <div className="db-row">
        {selected.map((id) => (
          <button
            key={id}
            aria-label={"Remove " + componentLabel(id)}
            onClick={() => remove(id)}
          >
            {componentLabel(id)} ×
          </button>
        ))}
      </div>
      <div className="db-row">
        <label>
          Search compounds
          <input
            type="search"
            placeholder="Name, formula or CAS number"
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
            value={family}
            onChange={(e) => {
              setFamily(e.target.value);
              setOffset(0);
            }}
          >
            <option value="">All families</option>
            {info.families.map((f) => (
              <option key={f} value={f}>
                {label(f)}
              </option>
            ))}
          </select>
        </label>
      </div>
      {!page ? (
        <p>{page === null ? "Could not load compounds." : "Searching…"}</p>
      ) : !page.total ? (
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
                {page.items.map((c) => {
                  const active = selected.includes(c.id);
                  return (
                    <Fragment key={c.id}>
                      <tr>
                        <th>
                          <button
                            aria-expanded={open === c.id}
                            onClick={() => setOpen(open === c.id ? "" : c.id)}
                          >
                            {open === c.id ? "▾" : "▸"} {c.name}
                          </button>
                        </th>
                        <td>{c.formula}</td>
                        <td>{c.cas}</td>
                        <td>
                          <span className="db-tag">
                            {c.liquid_data ? "Liquid data" : "Gas only"}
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
                      {open === c.id && (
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
          {page.total > 50 && (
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
