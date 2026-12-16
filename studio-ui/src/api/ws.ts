import { sessionToken } from "./http";
import type { WsEvent } from "./contracts";

// Serialize recovery with delivery so an older HTTP snapshot cannot overtake later events.
export function connectWs(
  onEvent: (event: WsEvent) => boolean,
  resync: () => Promise<void>,
  onConnection: (connected: boolean) => void,
  onError: (error: unknown) => void,
) {
  let stopped = false,
    attempt = 0,
    timer: number,
    socket: WebSocket,
    lastSeq = 0;
  function open() {
    const url = new URL("/ws", location.href);
    url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
    url.searchParams.set("token", sessionToken());
    const ws = (socket = new WebSocket(url));
    let queue = Promise.resolve();
    function enqueue(work: () => Promise<void>) {
      queue = queue
        .then(async () => {
          if (!stopped && ws.readyState === WebSocket.OPEN) await work();
        })
        .catch((error) => {
          onError(error);
          ws.close();
        });
    }
    ws.onopen = () =>
      enqueue(async () => {
        await resync();
        attempt = 0;
        onConnection(true);
      });
    ws.onmessage = (message) =>
      enqueue(async () => {
        const event: WsEvent = JSON.parse(message.data);
        if (event.seq <= lastSeq && event.type !== "resync_required") return;
        const gap = lastSeq > 0 && event.seq > lastSeq + 1;
        lastSeq = Math.max(lastSeq, event.seq);
        if (onEvent(event) || gap || event.type === "resync_required")
          await resync();
      });
    ws.onclose = () => {
      if (!stopped) {
        onConnection(false);
        timer = window.setTimeout(open, Math.min(15000, 500 * 2 ** attempt++));
      }
    };
  }
  open();
  return () => {
    stopped = true;
    clearTimeout(timer);
    socket.close();
  };
}
