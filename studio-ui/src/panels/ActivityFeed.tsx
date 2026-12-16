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
          <time>{e.timestamp}</time>{" "}
          <strong>{e.actor.replace(/^MCP:/, "")}</strong>{" "}
          <span className="tag">
            Revision {e.rev} · Update {e.state_seq}
          </span>{" "}
          {e.type === "activity_logged"
            ? e.message
            : e.type.replaceAll("_", " ")}{" "}
          {"status" in e && e.status}{" "}
          {"diff_summary" in e && e.diff_summary && (
            <details>
              <summary>Technical details</summary>
              <code>{JSON.stringify(e.diff_summary)}</code>
            </details>
          )}
        </div>
      ))}
    </div>
  );
}
