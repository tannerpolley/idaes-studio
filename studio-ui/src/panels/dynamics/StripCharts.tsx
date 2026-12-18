import { useEffect, useRef, useState } from "react";
import type uPlot from "uplot";
import "uplot/dist/uPlot.min.css";
import type { Run, Trace } from "../../api/dynamics";
import { useStudioStore } from "../../state/studioStore";
import { formatUnitName, unitName } from "../../utils/engineeringFormat";

const kinds = {
  cv: "Controlled variable",
  mv: "Manipulated variable",
  holdup: "Vessel inventory",
  input: "Disturbance",
};
const guides = {
  setpoint: "Setpoint",
  lower: "Lower bound",
  upper: "Upper bound",
};
const fmt = (n: number) => String(+n.toPrecision(7));
type Range = { min: number; max: number };

export function StripCharts({ run }: { run: Run }) {
  const theme = useStudioStore((s) => s.theme);
  const roots = useRef(new Map<string, HTMLDivElement>());
  const charts = useRef(new Map<string, uPlot>());
  const latest = useRef(run);
  const zoom = useRef<Range | null>(null);
  const [hover, read] = useState<number | null>(null);
  const [table, toggle] = useState(false);
  const [fallback, fail] = useState(false);
  const raw = table || fallback;
  const layout = JSON.stringify(
    run.series.map((t) => [t.id, t.setpoint, t.lower, t.upper]),
  );
  const timeUnits = unitName(run.dynamic.time_units);
  function scale(range: Range | null) {
    zoom.current = range;
    const { time } = latest.current;
    if (time.length < 2) return;
    for (const chart of charts.current.values()) {
      chart.setSelect({ left: 0, top: 0, width: 0, height: 0 }, false);
      chart.setScale("x", range ?? { min: time[0], max: time.at(-1)! });
    }
  }
  function redraw() {
    const { time, series } = latest.current;
    for (const t of series) {
      const chart = charts.current.get(t.id);
      if (!chart) continue;
      const lines = overlays(t).map(([_, value]) => time.map(() => value));
      chart.setData([time, t.values, ...lines]);
      if (zoom.current) chart.setScale("x", zoom.current);
    }
  }
  useEffect(() => {
    latest.current = run;
    redraw();
  }, [run]);
  const ready = run.time.length > 0;
  useEffect(() => {
    if (raw || !ready) return;
    let closed = false;
    const plots = charts.current;
    const observers: ResizeObserver[] = [];
    function dispose() {
      observers.forEach((o) => o.disconnect());
      plots.forEach((p) => p.destroy());
      plots.clear();
    }
    if (
      !window.ResizeObserver ||
      !roots.current.values().next().value?.clientWidth
    ) {
      fail(true);
      return;
    }
    import("uplot")
      .then(({ default: Plot }) => {
        if (closed) return;
        for (const t of latest.current.series) {
          const el = roots.current.get(t.id)!;
          const color = (name: string) =>
            getComputedStyle(el)
              .getPropertyValue("--" + name)
              .trim();
          const axis = {
            stroke: color("muted"),
            grid: { stroke: color("border") },
            ticks: { show: false },
            font: "10px monospace",
          };
          const size = () => ({
            width: el.clientWidth,
            height: el.clientHeight,
          });
          const chart = new Plot(
            {
              ...size(),
              padding: [9, 18, 0, 0],
              legend: { show: false },
              scales: { x: { time: false } },
              axes: [
                {
                  ...axis,
                  size: 21,
                  label: `Time (${timeUnits})`,
                  labelSize: 16,
                  labelFont: "11px sans-serif",
                },
                {
                  ...axis,
                  size: 78,
                  values: (_, vals) => vals.map((v) => fmt(v)),
                },
              ],
              cursor: {
                y: false,
                drag: { x: true, y: false, setScale: false },
                bind: {
                  dblclick: () => () => {
                    scale(null);
                    return null;
                  },
                },
              },
              series: [
                {},
                { stroke: color("accent"), width: 1.8 },
                ...overlays(t).map(() => ({
                  stroke: color("heat"),
                  dash: [5, 4],
                  points: { show: false },
                })),
              ],
              hooks: {
                setCursor: [
                  (u) => {
                    const index = u.cursor.idx;
                    read(index ?? null);
                    for (const other of plots.values())
                      if (other !== u)
                        other.setCursor(
                          {
                            left:
                              index == null
                                ? -10
                                : other.valToPos(
                                    u.posToVal(u.cursor.left!, "x"),
                                    "x",
                                  ),
                            top: 0,
                          },
                          false,
                        );
                  },
                ],
                setSelect: [
                  (u) => {
                    const { left, width } = u.select;
                    if (width > 2)
                      scale({
                        min: u.posToVal(left, "x"),
                        max: u.posToVal(left + width, "x"),
                      });
                  },
                ],
                draw: [
                  (u) => {
                    const { ctx, bbox } = u;
                    ctx.save();
                    ctx.beginPath();
                    ctx.rect(bbox.left, bbox.top, bbox.width, bbox.height);
                    ctx.clip();
                    ctx.strokeStyle = color("muted");
                    ctx.setLineDash([3, 5]);
                    for (const d of latest.current.dynamic.disturbances) {
                      for (const at of d.type === "step"
                        ? [d.start]
                        : [d.start, d.end]) {
                        const x = u.valToPos(at, "x", true);
                        ctx.beginPath();
                        ctx.moveTo(x, bbox.top);
                        ctx.lineTo(x, bbox.top + bbox.height);
                        ctx.stroke();
                      }
                    }
                    ctx.restore();
                  },
                ],
              },
            },
            undefined,
            el,
          );
          plots.set(t.id, chart);
          const observer = new ResizeObserver(() => {
            if (el.clientWidth) chart.setSize(size());
          });
          observer.observe(el);
          observers.push(observer);
        }
        redraw();
      })
      .catch(() => {
        if (!closed) {
          dispose();
          fail(true);
        }
      });
    return () => {
      closed = true;
      dispose();
    };
  }, [layout, theme, raw, ready, timeUnits]);
  if (!ready || !run.series.length)
    return <p>No solved samples available yet.</p>;
  const idx =
    hover != null && hover < run.time.length ? hover : run.time.length - 1;
  return (
    <>
      <div className="dy-row dy-time">
        <strong>
          Time · {fmt(run.time[idx])} {timeUnits}
        </strong>
        {run.dynamic.disturbances.length > 0 && <span>┆ Disturbance</span>}
        {!raw && <button onClick={() => scale(null)}>Reset Zoom</button>}
        {!fallback && (
          <button aria-pressed={table} onClick={() => toggle(!table)}>
            Data table
          </button>
        )}
      </div>
      {run.series.map((t) => {
        const label = t.label
          .replace(/\bconc[ _]mol[ _]comp\b/i, "Concentration")
          .replace(/\bflow[ _]mol[ _]comp\b/i, "Molar Flow")
          .replace(/\bmole[ _]frac[ _]comp\b/i, "Mole Fraction")
          .replaceAll("_", " ");
        const name = formatUnitName(t.unit) + " · " + label;
        const units = unitName(t.units);
        const metric =
          t.kind === "cv" &&
          run.metrics.find((m) => m.controller_id === t.controller_id);
        return (
          <section className="dy-strip" key={t.id}>
            <h3>{kinds[t.kind]}</h3>
            <div className="dy-row">
              <strong>{name}</strong>
              <output>
                {fmt(t.values[idx])} {units}
              </output>
            </div>
            <div className="dy-row">
              {overlays(t).map(([key, v]) => (
                <span className="dy-guide" key={key}>
                  ┅ {guides[key]} {fmt(v)} {units}
                </span>
              ))}
            </div>
            {raw ? (
              <div className="dy-scroll">
                <table>
                  <caption>{name}</caption>
                  <thead>
                    <tr>
                      <th>Time ({timeUnits})</th>
                      <th>Value ({units})</th>
                    </tr>
                  </thead>
                  <tbody>
                    {run.time.map((x, i) => (
                      <tr key={x}>
                        <td>{x}</td>
                        <td>{t.values[i]}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <div
                className="dy-plot"
                aria-label={name}
                ref={(el) => {
                  if (el) roots.current.set(t.id, el);
                  else roots.current.delete(t.id);
                }}
              />
            )}
            {metric && (
              <div className="dy-row">
                <span>
                  Peak deviation {fmt(metric.peak_deviation)} {units}
                </span>
                <span>
                  Overshoot {fmt(metric.overshoot)} {units}
                </span>
                <span>
                  {metric.settling_time === null
                    ? "Unsettled"
                    : "Settling time " +
                      fmt(metric.settling_time) +
                      " " +
                      timeUnits}
                </span>
              </div>
            )}
          </section>
        );
      })}
    </>
  );
}
function overlays(t: Trace) {
  return (Object.keys(guides) as (keyof typeof guides)[]).flatMap((k) =>
    t[k] === null ? [] : [[k, t[k]] as const],
  );
}
