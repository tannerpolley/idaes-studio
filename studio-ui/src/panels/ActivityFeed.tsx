import { create } from "zustand";
import type { WsEvent } from "../api/contracts";
import { actorName, label, message } from "../utils/engineeringFormat";
import { parseError } from "../utils/errors";
import { stageLabel } from "../utils/solve";
import "./diagnostics.css";

// The shell's MCP pulse buffer omits human and chat events. Keep the audit
// history mounted across tab changes without opening another WebSocket.
const useActivity = create<{ events: WsEvent[] }>(() => ({ events: [] }));

const BANNED_REPLACEMENTS = [
  [/\bMCP\b/g, "AI Assistant"],
  [/\bJSON\b/g, "data"],
  [/\bAPI\b/g, "service"],
  [/\bschema\b/gi, "format"],
  [/\bendpoint\b/gi, "route"],
  [/\bpatch\b/gi, "edit"],
  [/\bop\b/gi, "action"],
] as const;

function cleanText(raw: string): string {
  let out = message(raw);
  for (const [pattern, replacement] of BANNED_REPLACEMENTS) {
    out = out.replace(pattern, replacement);
  }
  return out.replace(/\s+/g, " ").trim();
}

function formatTime(timestamp: string): string {
  const parsed = new Date(timestamp);
  if (Number.isNaN(parsed.getTime())) return "—";
  return parsed.toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function formatEvent(e: WsEvent): string {
  switch (e.type) {
    case "activity_logged":
      return e.message === "Applied flowsheet patch"
        ? "Flowsheet updated"
        : cleanText(e.message);
    case "solve_started":
      return e.mode === "optimize"
        ? "Optimization started"
        : "Simulation started";
    case "solve_stage_changed":
      return stageLabel(e.stage);
    case "solve_finished": {
      const outcome =
        e.status === "converged"
          ? "Simulation converged"
          : e.status === "infeasible"
            ? "Simulation infeasible"
            : e.status === "cancelled"
              ? "Simulation stopped"
              : e.status === "timeout"
                ? "Simulation timed out"
                : "Simulation did not converge";
      return e.error ? `${outcome} — ${parseError(e.error).text}` : outcome;
    }
    case "diagnostics_updated":
      return "Diagnostics updated";
    case "workspace_reloaded":
      return "Workspace reloaded";
    case "model_state_updated":
      return "Specification updated";
    case "topology_changed":
      return "Flowsheet updated";
    default:
      return cleanText(label(e.type));
  }
}

export function recordActivity(event: WsEvent) {
  if (["heartbeat", "solve_iteration", "resync_required"].includes(event.type))
    return;
  useActivity.setState((s) => ({ events: [...s.events, event].slice(-500) }));
}

export default function ActivityFeed() {
  const events = useActivity((s) => s.events);
  return (
    <div className="sp activity-feed">
      {!events.length && <p>Waiting for workspace activity</p>}
      {events.map((e) => (
        <div key={e.seq} className="entry activity-entry">
          <time className="activity-time" dateTime={e.timestamp}>
            {formatTime(e.timestamp)}
          </time>
          <strong className="activity-actor">{actorName(e.actor)}</strong>
          <span className="activity-msg">{formatEvent(e)}</span>
        </div>
      ))}
    </div>
  );
}
