import { openResults, solve, undo, redo, setMode } from "../state/commands";
import { useState } from "react";
import {
  Activity,
  Camera,
  ChevronDown,
  Hexagon,
  Moon,
  Play,
  Plug,
  Square,
  Sun,
  Undo2,
  Redo2,
} from "lucide-react";
import { api } from "../api/http";
import { setStudio, showError, useStudioStore } from "../state/studioStore";
export function TopCommandBar() {
  const {
    projection,
    undoDepth,
    redoDepth,
    activeJob,
    theme,
    mcpClient,
    paretoPreviewSnapshot,
    staleWhileRunning,
  } = useStudioStore();
  const [pending, setPending] = useState(false);
  const locked =
    pending ||
    !!activeJob ||
    !!paretoPreviewSnapshot ||
    staleWhileRunning ||
    !projection;
  const dof = projection?.dof;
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
  return (
    <header className="command">
      <div className="brand">
        <Hexagon />
        <strong>
          IDAES <span>Studio</span>
        </strong>
      </div>
      <details>
        <summary>
          Project <ChevronDown />
        </summary>
        <div>
          {(["Project Files", "Snapshots"] as const).map((tab) => (
            <button
              key={tab}
              onClick={(e) => {
                setStudio({ leftRailTab: tab, leftRailOpen: true });
                e.currentTarget.closest("details")!.open = false;
              }}
            >
              {tab}
            </button>
          ))}
        </div>
      </details>
      <button
        className={
          "dof " + (dof === 0 ? "ok" : dof == null ? "" : dof > 0 ? "uc" : "oc")
        }
        onClick={() => openResults("Diagnostics")}
      >
        <Activity />
        Degrees of Freedom:{" "}
        {dof == null
          ? "—"
          : dof === 0
            ? "0 (Ready)"
            : dof > 0
              ? "+" + dof + " (Underspecified)"
              : dof + " (Overspecified)"}
      </button>
      <div className="segmented">
        {(["simulate", "optimize"] as const).map((mode) => (
          <button
            key={mode}
            disabled={locked}
            aria-pressed={(projection?.mode ?? "simulate") === mode}
            onClick={() => execute(() => setMode(mode))}
          >
            {mode === "simulate" ? "Simulation" : "Optimization"}
          </button>
        ))}
      </div>
      <button
        className={activeJob ? "cancel" : "run"}
        disabled={activeJob ? pending : locked}
        onClick={() => execute(solve)}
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
        title="Save Snapshot"
        aria-label="Save Snapshot"
        disabled={locked}
        onClick={() =>
          execute(async () => {
            await api.snapshots({ action: "save" });
            setStudio({ leftRailOpen: true, leftRailTab: "Snapshots" });
          })
        }
      >
        <Camera />
      </button>
      <button
        title="Undo"
        aria-label="Undo"
        disabled={locked || !undoDepth}
        onClick={() => execute(undo)}
      >
        <Undo2 />
      </button>
      <button
        title="Redo"
        aria-label="Redo"
        disabled={locked || !redoDepth}
        onClick={() => execute(redo)}
      >
        <Redo2 />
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
        onClick={() =>
          setStudio({ theme: theme === "dark" ? "light" : "dark" })
        }
      >
        {theme === "dark" ? <Sun /> : <Moon />}
      </button>
    </header>
  );
}
