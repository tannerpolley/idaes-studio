import { useEffect, useRef, useState } from "react";
import {
  Activity,
  Camera,
  ChevronDown,
  Hexagon,
  LoaderCircle,
  Moon,
  Play,
  Plug,
  Square,
  Sun,
  Undo2,
  Redo2,
  type LucideIcon,
} from "lucide-react";
import * as commands from "../state/commands";
import {
  isEmptyFlowsheet,
  isLocked,
  setStudio,
  showError,
  useStudioStore,
} from "../state/studioStore";
import { fixedLimitWarnings } from "../utils/limitWarnings";

function ProjectMenu({ name, busy }: { name: string | null; busy: boolean }) {
  const menu = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    function outside(e: Event) {
      if (!menu.current!.contains(e.target as Node)) menu.current!.open = false;
    }
    function escape(e: KeyboardEvent) {
      if (e.key !== "Escape" || !menu.current!.open) return;
      // Captured first, so Escape does not also clear the canvas selection.
      e.preventDefault();
      menu.current!.open = false;
      menu.current!.querySelector("summary")!.focus();
    }
    document.addEventListener("keydown", escape, true);
    document.addEventListener("pointerdown", outside);
    document.addEventListener("click", outside);
    return () => {
      document.removeEventListener("keydown", escape, true);
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("click", outside);
    };
  }, []);
  return (
    <details ref={menu} className="project">
      <summary
        aria-label={name ? "Project: " + name : "Project"}
        title={name ?? undefined}
      >
        <span>{name ?? "Project"}</span>
        {busy ? <LoaderCircle className="spin" /> : <ChevronDown />}
      </summary>
      <div>
        {(["Project Files", "Snapshots"] as const).map((tab) => (
          <button
            key={tab}
            onClick={() => {
              setStudio({ leftRailTab: tab, leftRailOpen: true });
              menu.current!.open = false;
            }}
          >
            {tab}
          </button>
        ))}
      </div>
    </details>
  );
}

export function TopCommandBar() {
  const state = useStudioStore();
  const {
    projection,
    diagnostics,
    undoDepth,
    redoDepth,
    activeJob,
    theme,
    mcpClient,
    pendingAction,
    projectName,
  } = state;
  const [pending, setPending] = useState(false);
  const locked = pending || isLocked(state);
  const empty = isEmptyFlowsheet(projection);
  const dof = projection?.dof;
  const limitCount = fixedLimitWarnings(
    diagnostics ?? projection?.diagnostics,
  ).length;
  async function execute(work: () => Promise<unknown>) {
    setPending(true);
    try {
      await work();
    } catch (error) {
      showError(error);
    } finally {
      setPending(false);
    }
  }
  // The button that started the pending action spins; anything else is a
  // project-wide action such as a reload, and spins on the project menu.
  const own = /^(Undo|Redo|Saving)/.exec(pendingAction ?? "")?.[1];
  const icon = (verb: string, Icon: LucideIcon) =>
    own === verb ? <LoaderCircle className="spin" /> : <Icon />;
  return (
    <header className="command" aria-busy={!!pendingAction}>
      <div className="brand">
        <Hexagon />
        <strong>
          IDAES <span>Studio</span>
        </strong>
      </div>
      <ProjectMenu name={projectName} busy={!!pendingAction && !own} />
      <button
        className={
          "dof " +
          (empty || dof == null
            ? ""
            : dof === 0
              ? limitCount > 0
                ? "oc"
                : "ok"
              : dof > 0
                ? "uc"
                : "oc")
        }
        onClick={() => commands.openResults("Diagnostics")}
      >
        <Activity />
        {empty
          ? "Empty flowsheet"
          : "Degrees of Freedom: " +
            (dof == null
              ? "—"
              : dof === 0
                ? limitCount > 0
                  ? `0 (${limitCount === 1 ? "1 input out of range" : `${limitCount} inputs out of range`})`
                  : "0 (Ready)"
                : dof > 0
                  ? "+" + dof + " (Underspecified)"
                  : dof + " (Overspecified)")}
      </button>
      <div className="segmented">
        {(["simulate", "optimize"] as const).map((mode) => (
          <button
            key={mode}
            disabled={locked}
            aria-pressed={(projection?.mode ?? "simulate") === mode}
            onClick={() => execute(() => commands.setMode(mode))}
          >
            {mode === "simulate" ? "Simulation" : "Optimization"}
          </button>
        ))}
      </div>
      <button
        className={activeJob ? "cancel" : "run"}
        disabled={activeJob ? pending : locked || empty}
        title={empty ? "Add equipment before running" : undefined}
        onClick={() => execute(async () => commands.solve())}
      >
        {activeJob ? (
          <>
            <Square />
            Stop
          </>
        ) : (
          <>
            <Play />
            Run
          </>
        )}
      </button>
      <button
        title="Save Snapshot (Ctrl+S)"
        aria-label="Save Snapshot"
        disabled={locked}
        onClick={() => execute(() => commands.saveSnapshot())}
      >
        {icon("Saving", Camera)}
      </button>
      <button
        title="Undo (Ctrl+Z)"
        aria-label="Undo"
        disabled={locked || !undoDepth}
        onClick={() => execute(commands.undo)}
      >
        {icon("Undo", Undo2)}
      </button>
      <button
        title="Redo (Ctrl+Y)"
        aria-label="Redo"
        disabled={locked || !redoDepth}
        onClick={() => execute(commands.redo)}
      >
        {icon("Redo", Redo2)}
      </button>
      <button
        aria-label="Connect AI"
        className="agent"
        title={mcpClient ? "AI Assistant connected" : "Connect AI"}
        onClick={() => setStudio({ connectOpen: true })}
      >
        {mcpClient ? <i className="dot" /> : <Plug />}
        <span>{mcpClient ? "AI Assistant" : "Connect AI"}</span>
      </button>
      <button
        aria-label="Toggle theme"
        title={theme === "dark" ? "Use light theme" : "Use dark theme"}
        onClick={() => commands.toggleTheme()}
      >
        {theme === "dark" ? <Sun /> : <Moon />}
      </button>
    </header>
  );
}
