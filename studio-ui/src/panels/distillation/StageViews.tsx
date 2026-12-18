import { useState, useRef, useEffect } from "react";
import type uPlot from "uplot";
import "uplot/dist/uPlot.min.css";
import type { Stage, Profile } from "../../api/distillation";
import { useStudioStore } from "../../state/studioStore";
import { chemical, fmt } from "./Display";

type View = "Temperature" | "Composition" | "Traffic" | "K-Values";
interface Field {
  label: string;
  read: (s: Stage) => number | null;
  color?: string;
  dashed?: boolean;
}
const temperature: Field = {
  label: "Temperature (K)",
  read: (s) => s.temperature_K,
};
const traffic: Field[] = [
  { label: "Liquid (mol/s)", read: (s) => s.liquid_flow_mol_s },
  {
    label: "Vapor (mol/s)",
    read: (s) => s.vapor_flow_mol_s,
    color: "heat",
    dashed: true,
  },
];
function fields(view: View, components: string[], selected: string[]): Field[] {
  if (view === "Temperature") return [temperature];
  if (view === "Traffic") return traffic;
  return components.flatMap((key, i) => {
    if (!selected.includes(key)) return [];
    const color = ["accent", "heat", "ok", "danger", "kkt"][i % 5],
      name = chemical(key);
    return view === "Composition"
      ? [
          { label: "x · " + name, read: (s: Stage) => s.x[key], color },
          {
            label: "y · " + name,
            read: (s: Stage) => s.y[key],
            color,
            dashed: true,
          },
        ]
      : [{ label: "K · " + name, read: (s: Stage) => s.k_values[key], color }];
  });
}
function Table({
  rows,
  columns,
  roles = false,
}: {
  rows: Stage[];
  columns: Field[];
  roles?: boolean;
}) {
  return (
    <div className="stage-scroll" tabIndex={0}>
      <table aria-label={roles ? "Stage table" : "Raw stage values"}>
        <thead>
          <tr>
            <th>Stage</th>
            {roles && <th>Role</th>}
            {columns.map((c) => (
              <th key={c.label}>{c.label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((s) => (
            <tr key={s.stage_index} data-feed={s.role === "feed"}>
              <th scope="row">{s.stage_index}</th>
              {roles && <td>{s.role}</td>}
              {columns.map((c) => (
                <td key={c.label}>{fmt(c.read(s))}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
export function StageTable({ stages, column: { components } }: Profile) {
  const [expanded, toggle] = useState(false);
  return (
    <>
      <button aria-pressed={expanded} onClick={() => toggle(!expanded)}>
        Component x, y and K
      </button>
      <Table
        rows={stages}
        roles
        columns={[
          temperature,
          { label: "Pressure (Pa)", read: (s) => s.pressure_Pa },
          { label: "Pressure drop (Pa)", read: (s) => s.pressure_drop_Pa },
          { label: "Duty (W)", read: (s) => s.heat_duty_W },
          ...traffic,
          ...(expanded
            ? [
                ...fields("Composition", components, components),
                ...fields("K-Values", components, components),
              ]
            : []),
        ]}
      />
    </>
  );
}
export function StagePlot({ profile, view }: { profile: Profile; view: View }) {
  const {
    stages,
    column: { components, feed_tray_location },
  } = profile;
  const [selected, setSelected] = useState(components),
    [log, setLog] = useState(false),
    [raw, setRaw] = useState(false),
    [fallback, fail] = useState(false);
  const theme = useStudioStore((s) => s.theme),
    root = useRef<HTMLDivElement>(null);
  const [previous, setPrevious] = useState(components);
  if (previous !== components) {
    setPrevious(components);
    const retained = components.filter((c) => selected.includes(c));
    setSelected(
      retained.length
        ? components.filter(
            (c) => selected.includes(c) || !previous.includes(c),
          )
        : components,
    );
  }
  const feed = feed_tray_location + 1;
  const columns = fields(view, components, selected);
  useEffect(() => {
    const el = root.current;
    if (!el) return;
    if (!window.ResizeObserver || !el.clientWidth || !el.clientHeight) {
      fail(true);
      return;
    }
    let closed = false,
      plot: uPlot | undefined,
      observer: ResizeObserver | undefined;
    import("uplot")
      .then(({ default: Plot }) => {
        if (closed) return;
        const color = (key = "accent") =>
          getComputedStyle(el)
            .getPropertyValue("--" + key)
            .trim();
        const axis = {
          stroke: color("muted"),
          grid: { stroke: color("border") },
          ticks: { show: false },
          font: "11px monospace",
        };
        const data: [number[], ...(number | null)[][]] = [
          stages.map((s) => s.stage_index),
          ...columns.map((c) =>
            stages.map((s) => {
              const v = c.read(s);
              return log && v !== null && v <= 0 ? null : v;
            }),
          ),
        ];
        if (log && !data.slice(1).some((row) => row.some((v) => v !== null))) {
          fail(true);
          return;
        }
        plot = new Plot(
          {
            width: el.clientWidth,
            height: el.clientHeight,
            padding: [22, 18, 0, 0],
            scales: { x: { time: false }, y: { distr: log ? 3 : 1 } },
            axes: [
              {
                ...axis,
                size: 26,
                space: 32,
                filter: (_, ticks) =>
                  ticks.map((t) => (Number.isInteger(t) ? t : null)),
              },
              { ...axis, size: 56 },
            ],
            legend: { show: false },
            series: [
              { label: "Stage" },
              ...columns.map((c) => ({
                label: c.label,
                stroke: color(c.color),
                width: 2,
                dash: c.dashed ? [5, 3] : undefined,
                spanGaps: false,
              })),
            ],
            hooks: {
              draw: [
                (u) => {
                  const { ctx, bbox } = u,
                    x = u.valToPos(feed, "x", true);
                  ctx.save();
                  const scale = window.devicePixelRatio || 1;
                  ctx.strokeStyle = ctx.fillStyle = color("muted");
                  ctx.lineWidth = 1.5 * scale;
                  ctx.setLineDash([2 * scale, 3 * scale]);
                  ctx.font = 11 * scale + "px monospace";
                  ctx.textAlign = "center";
                  const labelX = Math.max(
                    bbox.left,
                    Math.min(x, ctx.canvas.width - 35 * scale),
                  );
                  ctx.fillText(`Feed (S${feed})`, labelX, bbox.top - 6 * scale);
                  ctx.beginPath();
                  ctx.moveTo(x, bbox.top);
                  ctx.lineTo(x, bbox.top + bbox.height);
                  ctx.stroke();
                  ctx.restore();
                },
              ],
            },
          },
          data,
          el,
        );
        observer = new ResizeObserver(() => {
          if (el.clientWidth && el.clientHeight)
            plot?.setSize({ width: el.clientWidth, height: el.clientHeight });
        });
        observer.observe(el);
      })
      .catch(() => {
        if (!closed) fail(true);
      });
    return () => {
      closed = true;
      observer?.disconnect();
      plot?.destroy();
    };
  }, [theme, profile, view, selected, raw, log, fallback]);
  return (
    <>
      <div className="column-controls">
        {(view === "Composition" || view === "K-Values") &&
          components.map((key) => (
            <button
              key={key}
              aria-pressed={selected.includes(key)}
              onClick={() => {
                fail(false);
                setSelected(
                  selected.includes(key)
                    ? selected.filter((k) => k !== key)
                    : [...selected, key],
                );
              }}
            >
              {chemical(key)}
            </button>
          ))}
        {view === "K-Values" &&
          ["Linear", "Log"].map((label, i) => (
            <button
              key={label}
              aria-pressed={log === !!i}
              onClick={() => {
                fail(false);
                setLog(!!i);
              }}
            >
              {label}
            </button>
          ))}
        <button
          aria-pressed={raw || fallback}
          onClick={() => {
            setRaw(!(raw || fallback));
            fail(false);
          }}
        >
          {fallback ? "Retry chart" : "Raw table"}
        </button>
      </div>
      <h4>
        {view === "Composition" ? "Mole fraction" : view} by stage · Feed at{" "}
        {feed}
      </h4>
      {!columns.length ? (
        <p>Select a component.</p>
      ) : raw || fallback ? (
        <>
          {fallback && <p>Chart unavailable. Showing stage values.</p>}
          <Table rows={stages} columns={columns} />
        </>
      ) : (
        <>
          <div
            ref={root}
            role="img"
            aria-label={view + " by stage"}
            style={{ height: 240 }}
          />
          <div className="column-controls">
            {columns.map((c) => (
              <span key={c.label}>
                <i
                  style={{
                    borderTop:
                      "2px " +
                      (c.dashed ? "dashed" : "solid") +
                      " var(--" +
                      (c.color ?? "accent") +
                      ")",
                  }}
                />
                {c.label}
              </span>
            ))}
            <span>
              <i style={{ borderTop: "2px dotted var(--muted)" }} />
              Feed
            </span>
          </div>
        </>
      )}
    </>
  );
}
