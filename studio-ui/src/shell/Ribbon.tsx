import type { JsonValue } from "../api/contracts";
import { useState } from "react";
import { flushSync } from "react-dom";
import {
  Blocks,
  Equal,
  Variable,
  StepForward,
  Waypoints,
  Library,
  Network,
  Scan,
  Trash2,
  Zap,
  FlaskConical,
  Settings,
  History,
  Play,
  Square,
  ChartLine,
  Stethoscope,
  Power,
  Target,
  SlidersHorizontal,
  ChartScatter,
  Table2,
  NotebookText,
  Download,
  Printer,
  Bot,
  MessagesSquare,
  Plug,
  ChevronUp,
  ChevronDown,
  type LucideIcon,
} from "lucide-react";
import {
  isLocked,
  patch,
  ribbonTabs,
  setStudio,
  showError,
  useStudioStore,
} from "../state/studioStore";
import * as commands from "../state/commands";
import { exportTable } from "../panels/workspace/StreamTable";
import { setRibbonCollapsed } from "./chrome";
import { assistant, cannotRun, palette, runAction } from "./MenuBar";
import { SystemSelect } from "./StatusBar";
import { ContinuationDialog } from "./ContinuationDialog";
import "./shell.css";

export function Ribbon() {
  const s = useStudioStore(),
    { activeRibbonTab: tab, ribbonCollapsed } = s;
  const busy = isLocked(s);
  const noRun = cannotRun(s);
  const solver = s.projection?.topology?.solver as
    Record<string, JsonValue> | undefined;
  const options = (solver?.options ?? solver) as
    Record<string, JsonValue> | undefined;
  const [settings, edit] = useState(false);
  const [continuation, showContinuation] = useState(false);
  const units =
    s.multiSelection?.units ?? (s.selectedUnitId ? [s.selectedUnitId] : []);
  const canDelete =
    units.length || s.selectedArcId || s.multiSelection?.arcs.length;
  const dof = s.projection?.dof;
  function tool(
    title: string,
    Icon: LucideIcon,
    action: () => unknown,
    disabled = false,
    pressed?: boolean,
  ) {
    return (
      <button
        disabled={disabled}
        aria-pressed={pressed}
        onClick={() => runAction(action)}
      >
        <Icon />
        {title}
      </button>
    );
  }
  const optimization = () => commands.openResults("Optimization");
  return (
    <section className="ribbon">
      <nav role="tablist" aria-label="Simulator">
        {ribbonTabs.map((name) => (
          <button
            key={name}
            role="tab"
            aria-selected={name === tab}
            onClick={() => {
              setRibbonCollapsed(name === tab && !ribbonCollapsed);
              setStudio({ activeRibbonTab: name });
            }}
          >
            {name}
          </button>
        ))}
        <button
          aria-label={ribbonCollapsed ? "Expand Ribbon" : "Collapse Ribbon"}
          onClick={() => setRibbonCollapsed(!ribbonCollapsed)}
        >
          {ribbonCollapsed ? <ChevronDown /> : <ChevronUp />}
        </button>
      </nav>
      {!ribbonCollapsed && (
        <div className="tools" role="tabpanel" aria-label={tab}>
          {tab === "Flowsheet" && (
            <>
              <div>
                {tool("Equipment Palette", Blocks, () => palette())}
                {tool(
                  "Delete Selection",
                  Trash2,
                  () => commands.requestCanvas("delete"),
                  busy || !canDelete,
                )}
                <span className="group-label">Equipment</span>
              </div>
              <div>
                {tool(
                  "Auto Arrange",
                  Network,
                  () => commands.requestCanvas("layout"),
                  busy,
                )}
                {tool("Zoom to Fit", Scan, () => commands.requestCanvas("fit"))}
                {tool(
                  "Energy Streams",
                  Zap,
                  () => setStudio({ showEnergyStreams: !s.showEnergyStreams }),
                  false,
                  s.showEnergyStreams,
                )}
                <span className="group-label">Layout</span>
              </div>
              <div>
                {tool("Examples", Library, () =>
                  setStudio({ activeCenterTab: "Examples" }),
                )}
                <span className="group-label">Library</span>
              </div>
            </>
          )}
          {tab === "Setup" && (
            <>
              <div>
                {tool("Compounds & Thermodynamics", FlaskConical, () =>
                  setStudio({ activeCenterTab: "Compounds & Thermodynamics" }),
                )}
                <SystemSelect name="Setup unit system" />
                <span className="group-label">Properties</span>
              </div>
              <div>
                {tool("Solver Settings", Settings, () => edit(true), busy)}
                {tool("Snapshots", History, () =>
                  setStudio({ leftRailOpen: true, leftRailTab: "Snapshots" }),
                )}
                <span className="group-label">Configuration</span>
              </div>
            </>
          )}
          {tab === "Initialization" && (
            <>
              <div>
                <select
                  aria-label="Method"
                  value={s.initMethod}
                  onChange={(e) =>
                    setStudio({
                      initMethod: e.target.value as typeof s.initMethod,
                    })
                  }
                >
                  <option value="auto">Automatic</option>
                  <option value="hook">Project Routine</option>
                  <option value="sequential">
                    Sequential with Tear Streams
                  </option>
                  <option value="default">Unit by Unit</option>
                  <option value="legacy">Unit by Unit (Classic)</option>
                  <option value="block_triangular">Block Decomposition</option>
                </select>
                <span className="group-label">Method</span>
              </div>
              <div>
                <select
                  aria-label="Scope"
                  value={s.initScope}
                  onChange={(e) =>
                    setStudio({
                      initScope: e.target.value as typeof s.initScope,
                    })
                  }
                >
                  <option value="flowsheet">Whole Flowsheet</option>
                  <option value="selected" disabled={!units.length}>
                    Selected Equipment
                  </option>
                </select>
                <span className="group-label">Scope</span>
              </div>
              <div>
                {tool(
                  "Initialize",
                  Power,
                  () =>
                    commands.initialize({
                      strategy: s.initMethod,
                      targets:
                        s.initScope === "selected"
                          ? units.map((name) => "fs." + name)
                          : undefined,
                    }),
                  noRun || (s.initScope === "selected" && !units.length),
                )}
                {tool("Stop", Square, commands.cancel, !s.activeJob)}
                <span className="group-label">Run</span>
              </div>
              <div className="init-actions">
                <span className="init-metric">
                  Degrees of Freedom{" "}
                  <strong
                    style={{
                      color:
                        dof && s.projection?.mode !== "optimize"
                          ? "var(--danger)"
                          : undefined,
                    }}
                  >
                    {dof ?? "—"}
                  </strong>
                </span>
                {tool(
                  "Check Conditioning",
                  Stethoscope,
                  () => commands.runDiagnostics(["svd", "jacobian_cond"]),
                  busy,
                )}
                <span className="group-label">Pre-checks</span>
              </div>
              <div className="init-actions">
                {tool(
                  "Solve from Current Point",
                  StepForward,
                  commands.solveFromCurrentPoint,
                  noRun,
                )}
                {tool(
                  "Continuation Solve…",
                  Waypoints,
                  () => showContinuation(true),
                  noRun,
                )}
                <span className="group-label">Recovery</span>
              </div>
            </>
          )}
          {tab === "Simulation" && (
            <>
              <div>
                {tool("Solve Flowsheet", Play, commands.solve, noRun)}
                {tool("Stop", Square, commands.cancel, !s.activeJob)}
                <span className="group-label">Calculation</span>
              </div>
              <div>
                {tool(
                  "Run Diagnostics",
                  Stethoscope,
                  () => commands.runDiagnostics(),
                  busy,
                )}
                {tool("Convergence", ChartLine, () =>
                  commands.openResults("Convergence"),
                )}
                <span className="group-label">Analysis</span>
              </div>
            </>
          )}
          {tab === "Optimization" && (
            <>
              <div>
                {tool(
                  "Optimization Mode",
                  SlidersHorizontal,
                  () => commands.setMode("optimize"),
                  busy,
                  s.projection?.mode === "optimize",
                )}
                {tool("Objective & Decisions", Target, optimization)}
                <span className="group-label">Configuration</span>
              </div>
              <div>
                {tool("Sweep Setup…", ChartScatter, optimization)}
                <span className="group-label">Studies</span>
              </div>
            </>
          )}
          {tab === "Results" && (
            <>
              <div>
                {tool("Stream Table", Table2, () =>
                  setStudio({ activeCenterTab: "Stream Table" }),
                )}
                {tool("Results & Reports", NotebookText, () =>
                  commands.openResults("Summary Report"),
                )}
                {tool("Equations", Equal, () =>
                  commands.openResults("Equations"),
                )}
                {tool("Variables", Variable, () =>
                  commands.openResults("Variables"),
                )}
                <span className="group-label">Review</span>
              </div>
              <div>
                {tool(
                  "Export Table (CSV)",
                  Download,
                  exportTable,
                  !s.projection,
                )}
                {tool(
                  "Print Report",
                  Printer,
                  () => {
                    flushSync(() => commands.openResults("Summary Report"));
                    window.print();
                  },
                  !s.projection,
                )}
                <span className="group-label">Output</span>
              </div>
            </>
          )}
          {tab === "AI Assistant" && (
            <div>
              {tool("Build with AI", Bot, () => assistant("build"))}
              {tool("Ask Assistant", MessagesSquare, () => assistant("ask"))}
              {tool("Connect External Assistant", Plug, () =>
                setStudio({ connectOpen: true }),
              )}
              <span className="group-label">Assistant</span>
            </div>
          )}
        </div>
      )}
      {continuation && (
        <ContinuationDialog onClose={() => showContinuation(false)} />
      )}
      {settings && (
        <dialog
          open
          className="desktop-dialog"
          aria-label="Solver Settings"
          onKeyDown={(e) => {
            if (e.key === "Escape") edit(false);
          }}
        >
          <form
            key={s.rev}
            onSubmit={async (e) => {
              e.preventDefault();
              if (!options) return;
              const data = new FormData(e.currentTarget);
              try {
                const changes = {
                  max_iter: Number(data.get("iterations")),
                  tol: Number(data.get("tolerance")),
                };
                await patch({
                  op: "update_solver_config",
                  config: solver?.options
                    ? { options: { ...options, ...changes } }
                    : changes,
                });
                edit(false);
              } catch (error) {
                showError(error);
              }
            }}
          >
            <h3>Solver Settings</h3>
            {!options && (
              <p role="alert">Current solver settings are unavailable.</p>
            )}
            <label>
              Max Iterations
              <input
                autoFocus
                type="number"
                min="1"
                name="iterations"
                defaultValue={String(options?.max_iter ?? "")}
                required
              />
            </label>
            <label>
              Tolerance
              <input
                type="number"
                min="1e-300"
                step="any"
                name="tolerance"
                defaultValue={String(options?.tol ?? "")}
                required
              />
            </label>
            <button disabled={busy || !options}>Apply</button>
            <button type="button" onClick={() => edit(false)}>
              Cancel
            </button>
          </form>
        </dialog>
      )}
    </section>
  );
}
