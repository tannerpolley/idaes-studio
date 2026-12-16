import { label as statusLabel, message } from "../utils/engineeringFormat";
import { useState, useEffect, useRef } from "react";
import type { ParetoPoint, ModelProjection } from "../api/contracts";
import { sessionToken } from "../api/http";
import { previewSnapshot, showError } from "../state/studioStore";

export default function ParetoChart({ points }: { points: ParetoPoint[] }) {
  const [selected, select] = useState<string>();
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  if (!points.length) return null;
  const x = points.map((p) => p.epsilon),
    y = points.flatMap((p) =>
      p.objective != null && p.status === "converged" ? [p.objective] : [],
    );
  const low = Math.min(...x),
    high = Math.max(...x),
    min = Math.min(...y),
    max = Math.max(...y);
  async function view(name: string) {
    pending.current?.abort();
    const controller = (pending.current = new AbortController());
    try {
      const r = await fetch(
        "/api/snapshots/" + encodeURIComponent(name) + "/model",
        {
          signal: controller.signal,
          headers: { Authorization: "Bearer " + sessionToken() },
        },
      );
      if (!r.ok) throw Error(await r.text());
      const model: ModelProjection = await r.json();
      if (!model.struct_hash || !model.topology)
        throw Error("Snapshot projection unavailable");
      if (!controller.signal.aborted) {
        previewSnapshot(model);
        select(name);
      }
    } catch (e) {
      if (!controller.signal.aborted) showError(e);
    }
  }
  return (
    <>
      <svg
        className="pareto"
        viewBox="0 0 300 188"
        aria-label="Objective versus epsilon"
      >
        <path d="M57 20V132H286" stroke="currentColor" fill="none" />
        <text x="5" y="12">
          Objective
        </text>
        {y.length > 0 && (
          <>
            <text x="52" y="31" textAnchor="end">
              {max.toPrecision(3)}
            </text>
            {min !== max && (
              <text x="52" y="127" textAnchor="end">
                {min.toPrecision(3)}
              </text>
            )}
          </>
        )}
        <text x="62" y="168">
          {low}
        </text>
        <text x="280" y="168" textAnchor="end">
          {high}
        </text>
        <text x="170" y="182" textAnchor="middle">
          ε constraint
        </text>
        {points.map((p, i) => {
          const cx =
              high === low
                ? 170
                : 64 + (216 * (p.epsilon - low)) / (high - low),
            cy =
              p.objective == null || p.status !== "converged"
                ? 144
                : max === min
                  ? 28
                  : 124 - (96 * (p.objective - min)) / (max - min);
          const valid = p.status === "converged" && p.snapshot,
            label =
              "ε " +
              p.epsilon +
              " · " +
              statusLabel(p.status) +
              " · " +
              (p.objective ?? "—");
          return (
            <g
              key={i}
              transform={"translate(" + cx + "," + cy + ")"}
              role={valid ? "button" : "img"}
              aria-label={label}
              tabIndex={valid ? 0 : undefined}
              onClick={() => valid && view(valid)}
              onKeyDown={(e) => {
                if (valid && ["Enter", " "].includes(e.key)) {
                  e.preventDefault();
                  void view(valid);
                }
              }}
            >
              <title>{label}</title>
              {p.status === "converged" ? (
                <circle
                  r={valid && selected === valid ? 7 : 5}
                  fill="var(--ok)"
                />
              ) : (
                <path
                  d="M-4 -4L4 4M4 -4L-4 4"
                  stroke="var(--danger)"
                  strokeWidth="2"
                />
              )}
            </g>
          );
        })}
      </svg>
      {points.map((p, i) => (
        <div key={i} className={p.status === "converged" ? "" : "oc"}>
          ε {p.epsilon} · {statusLabel(p.status)} · {p.objective ?? "—"}{" "}
          {p.error && message(p.error.message)}
        </div>
      ))}
    </>
  );
}
