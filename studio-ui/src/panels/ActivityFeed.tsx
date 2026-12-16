import { actorName, label, message } from "../utils/engineeringFormat";
import { create } from "zustand";
import type { WsEvent } from "../api/contracts";

// The shell's MCP pulse buffer omits human and chat events. Keep the audit
// history mounted across tab changes without opening another WebSocket.
const useActivity = create<{ events: WsEvent[] }>(() => ({ events: [] }));
export function recordActivity(event: WsEvent) {
  if (["heartbeat", "solve_iteration", "resync_required"].includes(event.type))
    return;
  useActivity.setState((s) => ({ events: [...s.events, event].slice(-500) }));
}
export default function ActivityFeed() {
  const events = useActivity((s) => s.events);
  return (
    <div className="sp">
      {!events.length && <p>Waiting for workspace activity</p>}
      {events.map((e) => (
        <div key={e.seq} className="entry">
          <time>{new Date(e.timestamp).toLocaleTimeString()}</time>{" "}
          <strong>{actorName(e.actor)}</strong>{" "}
          {e.type === "activity_logged"
            ? e.message === "Applied flowsheet patch"
              ? "updated the flowsheet"
              : message(e.message)
            : e.type === "solve_finished"
              ? "Simulation " + message(e.status)
              : label(e.type)}
        </div>
      ))}
    </div>
  );
}
