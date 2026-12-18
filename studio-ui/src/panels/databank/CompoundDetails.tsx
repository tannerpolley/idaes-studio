import { useState, useEffect } from "react";
import {
  getCompound,
  type CompoundDetail,
  type SourceInfo,
} from "../../api/databank";
import { sourceLabel } from "./labels";
export function CompoundDetails({
  id,
  sources,
}: {
  id: string;
  sources: SourceInfo[];
}) {
  const [detail, setDetail] = useState<CompoundDetail | null>();
  useEffect(() => {
    const c = new AbortController();
    getCompound(id, c.signal)
      .then((d) => {
        if (!c.signal.aborted) setDetail(d);
      })
      .catch(() => {
        if (!c.signal.aborted) setDetail(null);
      });
    return () => c.abort();
  }, [id]);
  if (!detail)
    return (
      <p>
        {detail === null ? "Could not load properties." : "Loading properties…"}
      </p>
    );
  return (
    <table>
      <thead>
        <tr>
          {["Property", "Value", "Units", "Valid range (K)", "Source"].map(
            (h) => (
              <th key={h}>{h}</th>
            ),
          )}
        </tr>
      </thead>
      <tbody>
        {detail.properties.map((p, i) => (
          <tr key={i}>
            <th>
              {p.label} {p.derived && <span className="db-tag">Derived</span>}
            </th>
            <td>{p.value ?? "—"}</td>
            <td>{p.units}</td>
            <td>{p.t_range?.join(" – ") ?? "—"}</td>
            <td>
              {p.source === "derived" ? "—" : sourceLabel(p.source, sources)}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
