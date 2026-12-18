import type {
  Amount,
  Diagnostic,
  Evaluation,
  Kpi,
  MonteCarlo,
  Study,
  Tornado,
} from "../../api/costing";
import { formatUnitName } from "../../utils/engineeringFormat";
import { Badge, friendly, names, report, title as category } from "./common";
const format = (x: number) =>
  x.toLocaleString("en-US", { maximumSignificantDigits: 6 });
function money(a: Amount) {
  return a.value === null
    ? friendly(a.reason, "Not reported")
    : format(a.value) + " " + friendly(a.units, "fraction");
}
function Value({ a }: { a: Amount }) {
  return (
    <>
      {money(a)}{" "}
      <span>
        {a.provenance.map((tag) => (
          <Badge key={tag} tag={tag} />
        ))}
      </span>
    </>
  );
}
function Evidence({ d }: { d: Diagnostic }) {
  return (
    <p>
      {d.stage === "solve" ? "Process" : category(d.stage)} ·{" "}
      {report(d.message)}{" "}
      {d.max_scaled_residual !== null &&
        " · Maximum scaled residual " + format(d.max_scaled_residual)}{" "}
      {d.bound_violations !== null &&
        " · Bound violations " + d.bound_violations}
    </p>
  );
}
function Breakdown({
  title,
  rows,
}: {
  title: string;
  rows: [string, React.ReactNode, Amount, string?][];
}) {
  const maximum =
    Math.max(...rows.map(([, , a]) => Math.abs(a.value ?? 0))) || 1;
  return (
    <table>
      <caption>{title}</caption>
      <thead>
        <tr>
          <th>Item</th>
          <th>Basis</th>
          <th>Amount</th>
        </tr>
      </thead>
      <tbody>
        {rows.map(([name, basis, a, tier], i) => (
          <tr key={i}>
            <th scope="row">{name}</th>
            <td>{basis}</td>
            <td>
              {tier} <Value a={a} />
              {a.value !== null && (
                <div
                  className="tea-bar"
                  aria-hidden="true"
                  style={{
                    width: (100 * Math.abs(a.value)) / maximum + "%",
                  }}
                />
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
export function Results({ result: r }: { result: Evaluation }) {
  const diagnostics = r.diagnostics.map((d, i) => <Evidence key={i} d={d} />);
  return (
    <>
      <h3>
        {r.status === "ok"
          ? "Screening estimate"
          : "Calculation incomplete · evidence only"}{" "}
        · USD {r.costing.basis.target_year}
      </h3>
      <p>
        ISBL · {friendly(r.costing.scope.isbl)} · OSBL ·{" "}
        {friendly(r.costing.scope.osbl)}
      </p>
      {r.warnings.map((w, i) => (
        <p key={i} className="tea-warn">
          {report(w)}
        </p>
      ))}
      {r.diagnostics.length > 0 &&
        (r.status === "ok" ? (
          <details>
            <summary>Verification details</summary>
            {diagnostics}
          </details>
        ) : (
          diagnostics
        ))}
      <div className="tea-cards">
        {[
          ...Object.entries(names).map(
            ([k, label]) =>
              [
                k === "levelized_cost" ? r.costing.product.metric : label,
                r.kpis[k as Kpi],
              ] as const,
          ),
          ["Working capital", r.working_capital] as const,
          ["Annual production", r.production] as const,
        ].map(([label, a]) => (
          <div key={label}>
            {label}
            <strong>
              <Value a={a} />
            </strong>
          </div>
        ))}
      </div>
      <div className="tea-pair">
        <Breakdown
          title="CAPEX by equipment"
          rows={r.equipment.map((e) => {
            const usePurchase =
              e.installed.value === null && e.purchased.value !== null;
            return [
              e.unit_id
                ? formatUnitName(e.unit_id)
                : friendly(e.label, "Plant additions"),
              <>
                <div>
                  Native · {category(e.basis)} · <Value a={e.native} />
                </div>
                <div>
                  {usePurchase ? "Installed" : "Purchased"} ·{" "}
                  <Value a={usePurchase ? e.installed : e.purchased} />
                </div>
              </>,
              usePurchase ? e.purchased : e.installed,
              usePurchase ? "Purchased" : "Installed",
            ];
          })}
        />
        <Breakdown
          title="Annual OPEX by category"
          rows={r.expenses.map((e) => [
            category(e.label),
            category(e.kind),
            e.annual_cost,
          ])}
        />
      </div>
    </>
  );
}
function Histogram({ study: s }: { study: MonteCarlo }) {
  const { stats, histogram: h } = s;
  if (!stats || !h.length) return <p>No successful samples.</p>;
  const units = friendly(s.base.kpis[s.metric].units, "fraction");
  const peak = Math.max(...h.map((b) => b.count), 1),
    start = h[0].left,
    end = h[h.length - 1].right;
  return (
    <>
      <p>
        Seed {s.seed} ·{" "}
        {Object.entries(stats)
          .map(
            ([key, v]) =>
              (key.startsWith("p") ? key.toUpperCase() : category(key)) +
              " " +
              format(v) +
              " " +
              units,
          )
          .join(" · ")}
      </p>
      <svg
        role="img"
        aria-label="Histogram with percentile markers"
        fontSize="11"
        viewBox="0 0 480 190"
      >
        <text x="4" y="16">
          Count
        </text>
        <path d="M42 56V156H468" stroke="currentColor" fill="none" />
        <text x="36" y="60" textAnchor="end">
          {peak}
        </text>
        <text x="36" y="156" textAnchor="end">
          0
        </text>
        {h.map((b, i) => (
          <rect
            key={i}
            x={43 + (i * 426) / h.length}
            width={Math.max(0.5, 426 / h.length - 1.5)}
            height={(100 * b.count) / peak}
            y={156 - (100 * b.count) / peak}
            fill="var(--ok)"
          />
        ))}
        {(["p10", "p50", "p90"] as const).map((k, i) => {
          const x =
            end === start
              ? 255
              : 42 + (426 * (stats[k] - start)) / (end - start);
          return (
            <g key={k}>
              <line
                x1={x}
                x2={x}
                y1={20 + i * 16}
                y2={156}
                stroke="currentColor"
                strokeDasharray="4 2"
              />
              <text
                x={Math.max(54, Math.min(464, x))}
                y={16 + i * 16}
                stroke="var(--surface)"
                strokeWidth="3"
                paintOrder="stroke"
                textAnchor="middle"
              >
                {k.toUpperCase()}
              </text>
            </g>
          );
        })}
        <text x="42" y="176">
          {format(start)} {units}
        </text>
        <text x="468" y="176" textAnchor="end">
          {format(end)} {units}
        </text>
      </svg>
      <details>
        <summary>Histogram data</summary>
        <table>
          <thead>
            <tr>
              <th>From ({units})</th>
              <th>To ({units})</th>
              <th>Count</th>
            </tr>
          </thead>
          <tbody>
            {h.map((b, i) => (
              <tr key={i}>
                <td>{format(b.left)}</td>
                <td>{format(b.right)}</td>
                <td>{b.count}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </>
  );
}
function Curve({ study: s }: { study: Study }) {
  const xs = s.points.map((p) => p.values[0]),
    ys = s.points.flatMap((p) =>
      p.status === "ok" && p.result.value !== null ? [p.result.value] : [],
    );
  if (!ys.length) return <p>No defined points.</p>;
  const xmin = Math.min(...xs),
    xmax = Math.max(...xs),
    ymin = Math.min(...ys),
    ymax = Math.max(...ys);
  const pts = s.points.map((p) =>
    p.status === "ok" && p.result.value !== null
      ? {
          x: 86 + (380 * (p.values[0] - xmin)) / (xmax - xmin || 1),
          y:
            ymax === ymin
              ? 85
              : 150 - (130 * (p.result.value - ymin)) / (ymax - ymin || 1),
        }
      : null,
  );
  return (
    <svg
      fontSize="11"
      viewBox="0 0 480 204"
      role="img"
      aria-label="Sensitivity curve"
    >
      <path d="M86 16V150H470" fill="none" stroke="var(--border)" />
      <text x="80" textAnchor="end" y={ymax === ymin ? 89 : 24}>
        {format(ymax)}
      </text>
      {ymin !== ymax && (
        <text x="80" textAnchor="end" y="150">
          {format(ymin)}
        </text>
      )}
      {pts.includes(null) && (
        <text x="80" textAnchor="end" y="169">
          Missing
        </text>
      )}
      <text x="86" y="193">
        {format(xmin)}
      </text>
      <text x="466" textAnchor="end" y="193">
        {format(xmax)}
      </text>
      {pts.map((p, i) => {
        const prev = pts[i - 1];
        return p ? (
          <g key={i}>
            {prev && (
              <line
                x1={prev.x}
                x2={p.x}
                y1={prev.y}
                y2={p.y}
                stroke="currentColor"
                strokeWidth="2"
              />
            )}
            <circle cx={p.x} cy={p.y} r="4" fill="var(--ok)" />
          </g>
        ) : (
          <text
            key={i}
            x={86 + (380 * (xs[i] - xmin)) / (xmax - xmin || 1)}
            y="170"
            textAnchor="middle"
            fontSize="15"
          >
            ×
          </text>
        );
      })}
    </svg>
  );
}
function Divergence({
  study: s,
  labels,
}: {
  study: Tornado;
  labels: string[];
}) {
  const base = s.base.kpis[s.metric],
    points = new Map(s.points.map((p) => [p.index, p]));
  const delta = (i: number) => {
    const p = points.get(i);
    return base.value !== null && p?.status === "ok" && p.result.value !== null
      ? p.result.value - base.value
      : null;
  };
  const max =
    Math.max(...s.points.map((p) => Math.abs(delta(p.index) ?? 0))) || 1;
  return (
    <table>
      <caption>Tornado · baseline {money(base)}</caption>
      <thead>
        <tr>
          <th>Driver</th>
          <th>Low / High</th>
          <th>Swing ({friendly(base.units, "fraction")})</th>
        </tr>
      </thead>
      <tbody>
        {[...s.rows]
          .sort((a, b) => (b.swing ?? -1) - (a.swing ?? -1))
          .map((r) => (
            <tr key={r.driver_index}>
              <th scope="row">{labels[r.driver_index]}</th>
              <td>
                {[r.low_index, r.high_index].map((idx, i) => {
                  const v = delta(idx),
                    pct = ((v ?? 0) * 50) / max;
                  return (
                    <div key={idx}>
                      {i ? "High" : "Low"} · {money(points.get(idx)!.result)}
                      <div className="tea-axis">
                        {v !== null && (
                          <div
                            className="tea-bar"
                            style={{
                              marginLeft: 50 + Math.min(0, pct) + "%",
                              width: Math.abs(pct) + "%",
                            }}
                          />
                        )}
                      </div>
                    </div>
                  );
                })}
              </td>
              <td>{r.swing === null ? "Undefined" : format(r.swing)}</td>
            </tr>
          ))}
      </tbody>
    </table>
  );
}
export function StudyResults({
  study: s,
  labels,
}: {
  study: Study | MonteCarlo | Tornado;
  labels: string[];
}) {
  const c = s.counts,
    mc = "histogram" in s;
  const cases = mc ? s.points.filter((p) => p.status !== "ok") : s.points;
  return (
    <>
      <h3>
        {s.metric === "levelized_cost"
          ? s.base.costing.product.metric
          : names[s.metric]}{" "}
        · {friendly(s.base.kpis[s.metric].units, "fraction")}
      </h3>
      <p>
        {c.requested} requested · {c.ok} successful · {c.failed} failed ·{" "}
        {c.undefined} undefined · {c.not_run} not run
      </p>
      {mc && c.ok < c.requested && (
        <p role="alert">Partial distribution · successful samples only</p>
      )}
      {mc ? (
        <Histogram study={s} />
      ) : "rows" in s ? (
        <Divergence study={s} labels={labels} />
      ) : (
        <>
          <p>{labels[0]} · × marks missing results</p>
          <Curve study={s} />
        </>
      )}
      <details open={!mc}>
        <summary>
          {mc ? "Inspect unsuccessful cases" : "Study points"} ({cases.length})
        </summary>
        <table>
          <thead>
            <tr>
              <th>Case</th>
              {labels.map((l, i) => (
                <th key={i}>{l}</th>
              ))}
              <th>Outcome</th>
            </tr>
          </thead>
          <tbody>
            {cases.map((p) => (
              <tr key={p.index}>
                <th scope="row">{p.index}</th>
                {p.values.map((v, i) => (
                  <td key={i}>{format(v)}</td>
                ))}
                <td>
                  {friendly(p.status)} · {money(p.result)}
                  {p.diagnostic && <Evidence d={p.diagnostic} />}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </>
  );
}
