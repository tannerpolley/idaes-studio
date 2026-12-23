import { useEffect, useRef, useState } from "react";
import type uPlot from "uplot";
import "uplot/dist/uPlot.min.css";
import { openResults } from "../state/commands";
import { isStale, useStudioStore } from "../state/studioStore";
import { solveReason, solveSummary, stageLabel } from "../utils/solve";
import "./diagnostics.css";

export default function SolverChart() {
  const rows = useStudioStore((s) => s.iterations);
  const theme = useStudioStore((s) => s.theme);
  const solveStatus = useStudioStore((s) => s.solveStatus);
  const lastSolve = useStudioStore((s) => s.lastSolve);
  const activeJob = useStudioStore((s) => s.activeJob);
  const error = useStudioStore((s) => s.error);
  const stale = useStudioStore(
    (s) =>
      isStale(s) ||
      ((s.lastSolve?.status === "failed" ||
        s.lastSolve?.status === "infeasible") &&
        s.rev > s.lastSolve.rev),
  );

  const [raw, toggle] = useState(false);
  const [fallback, fail] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const plot = useRef<uPlot | null>(null);
  const hasRows = rows.length > 0;
  const isFailed =
    solveStatus === "failed" ||
    solveStatus === "infeasible" ||
    lastSolve?.status === "failed" ||
    lastSolve?.status === "infeasible";

  useEffect(() => {
    const el = root.current;
    if (!el || !hasRows || raw || fallback) return;
    if (!window.ResizeObserver || !el.clientWidth || !el.clientHeight) {
      fail(true);
      return;
    }
    let closed = false,
      observer: ResizeObserver | undefined;
    import("uplot")
      .then(({ default: Plot }) => {
        if (closed) return;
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
        const chart = (plot.current = new Plot(
          {
            width: el.clientWidth,
            height: el.clientHeight,
            padding: [8, 12, 0, 0],
            scales: { x: { time: false }, y: { distr: 3 } },
            axes: [
              { ...axis, size: 22 },
              {
                ...axis,
                size: 64,
                values: (_, vals) => vals.map((v) => v?.toExponential() ?? ""),
              },
            ],
            legend: { show: false },
            series: [
              { label: "Iteration" },
              {
                label: "Primal infeasibility",
                stroke: color("accent"),
                width: 1.6,
              },
              {
                label: "Dual infeasibility",
                stroke: color("kkt"),
                width: 1.6,
                dash: [5, 3],
              },
            ],
            hooks: {
              draw: [
                (u) => {
                  const ctx = u.ctx;
                  ctx.save();
                  ctx.strokeStyle = color("uc");
                  for (const row of useStudioStore.getState().iterations)
                    if (row.restoration) {
                      const x = u.valToPos(row.iter, "x", true);
                      ctx.beginPath();
                      ctx.moveTo(x, u.bbox.top);
                      ctx.lineTo(x, u.bbox.top + u.bbox.height);
                      ctx.stroke();
                    }
                  ctx.restore();
                },
              ],
            },
          },
          undefined,
          el,
        ));
        observer = new ResizeObserver(() => {
          if (el.clientHeight && el.clientWidth)
            chart.setSize({ width: el.clientWidth, height: el.clientHeight });
        });
        observer.observe(el);
        update();
      })
      .catch(() => {
        if (!closed) fail(true);
      });
    return () => {
      closed = true;
      observer?.disconnect();
      plot.current?.destroy();
      plot.current = null;
    };
  }, [raw, theme, hasRows, fallback]);
  function update() {
    const rows = useStudioStore.getState().iterations;
    // Zero has no position on a log scale. Preserve it in the iteration log.
    plot.current?.setData([
      rows.map((r) => r.iter),
      ...(["inf_pr", "inf_du"] as const).map((k) =>
        rows.map((r) => (r[k] > 0 ? r[k] : null)),
      ),
    ]);
  }
  useEffect(update, [rows]);

  const summaryText = solveSummary(lastSolve);
  const outcomeDetail =
    lastSolve?.message ||
    error ||
    (lastSolve?.iterations != null || lastSolve?.primalInfeasibility != null
      ? "The iteration history of this run is not available."
      : lastSolve?.status === "converged"
        ? "No solver iterations were recorded."
        : "The solver stopped before recording iterations.");

  return (
    <div className="sp convergence">
      <div className="line">
        <span className="primal">━ Primal infeasibility</span>
        <span className="dual">┅ Dual infeasibility</span>
        <span className="uc">│ restoration</span>
        {activeJob && (
          <span className="conv-stage">{stageLabel(activeJob.stage)}</span>
        )}
        <button
          type="button"
          aria-pressed={raw}
          onClick={() => toggle(!raw)}
        >
          Iteration details
        </button>
      </div>
      {lastSolve && !activeJob && (
        <div className="conv-summary" role="status">
          <strong>{summaryText}</strong>
          {stale && (
            <span className="conv-stale">
              Results out of date — edited since last solve
            </span>
          )}
          {!stale && solveReason(lastSolve) && (
            <span>{solveReason(lastSolve)}</span>
          )}
          {hasRows && isFailed && lastSolve.message && (
            <span>{lastSolve.message}</span>
          )}
          {hasRows && isFailed && (
            <button type="button" onClick={() => openResults("Diagnostics")}>
              Open Diagnostics
            </button>
          )}
        </div>
      )}
      {!hasRows ? (
        activeJob ? (
          <div className="conv-empty">
            <p>{stageLabel(activeJob.stage)}…</p>
          </div>
        ) : isFailed || lastSolve ? (
          <div className="conv-empty">
            {!lastSolve && (
              <strong>
                {solveStatus === "infeasible"
                  ? "Infeasible"
                  : "Did not converge"}
              </strong>
            )}
            <p>{outcomeDetail}</p>
            {lastSolve?.status !== "converged" && (
              <button type="button" onClick={() => openResults("Diagnostics")}>
                Open Diagnostics
              </button>
            )}
          </div>
        ) : (
          <p>Run the simulation to view convergence.</p>
        )
      ) : raw || fallback ? (
        <pre>
          {[
            "Iteration | Objective | Primal infeasibility | Dual infeasibility | Log barrier | Step norm | Log regularization | Dual step | Primal step | Line searches",
            ...rows.map((r) =>
              [
                r.iter + (r.restoration ? "r" : ""),
                r.obj,
                r.inf_pr,
                r.inf_du,
                r.lg_mu,
                r.d_norm,
                r.lg_rg,
                r.alpha_du,
                r.alpha_pr,
                r.ls,
              ]
                .map((v) => v ?? "—")
                .join(" "),
            ),
          ].join("\n")}
        </pre>
      ) : (
        <div
          ref={root}
          className="plot"
          aria-label="IPOPT log infeasibility by iteration"
        />
      )}
    </div>
  );
}
