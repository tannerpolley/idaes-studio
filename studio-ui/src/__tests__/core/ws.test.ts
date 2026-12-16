import { afterEach, expect, it, vi } from "vitest";
import { connectWs } from "../../api/ws";
import { sessionToken } from "../../api/http";
afterEach(() => {
  vi.unstubAllGlobals();
  sessionStorage.clear();
});
it("authenticates, rejects duplicate events and resyncs on gaps and explicit requests", async () => {
  history.replaceState(null, "", "/?token=project-key");
  expect(sessionToken()).toBe("project-key");
  expect(location.search).toBe("");
  let socket: MockSocket;
  class MockSocket {
    static OPEN = 1;
    readyState = 1;
    onopen!: () => void;
    onmessage!: (m: { data: string }) => void;
    constructor(public url: URL) {
      socket = this;
    }
    close() {
      this.readyState = 3;
    }
  }
  vi.stubGlobal("WebSocket", MockSocket);
  const sync = vi.fn(async () => {});
  const receive = vi.fn(() => false);
  const stop = connectWs(receive, sync, vi.fn(), vi.fn());
  expect(socket!.url.searchParams.get("token")).toBe("project-key");
  socket!.onopen();
  for (const [seq, type] of [
    [1, "heartbeat"],
    [1, "heartbeat"],
    [3, "heartbeat"],
    [4, "resync_required"],
  ])
    socket!.onmessage({ data: JSON.stringify({ seq, type }) });
  await vi.waitFor(() => expect(sync).toHaveBeenCalledTimes(3));
  expect(receive).toHaveBeenCalledTimes(3);
  stop();
  expect(socket!.readyState).toBe(3);
});

it("reads split SSE frames through authenticated POST", async () => {
  const { api } = await import("../../api/http");
  history.replaceState(null, "", "/#token=chat-key");
  const fetchMock = vi.fn(
    async () =>
      new Response(
        new ReadableStream({
          start(controller) {
            for (const part of [
              'data: {"type":"delta","te',
              'xt":"hello"}\r\n\r',
              '\ndata: {"type":"done"}\n\n',
            ])
              controller.enqueue(new TextEncoder().encode(part));
            controller.close();
          },
        }),
      ),
  );
  vi.stubGlobal("fetch", fetchMock);
  const events = [];
  for await (const event of api.chat({ message: "Hi" })) events.push(event);
  expect(events).toEqual([{ type: "delta", text: "hello" }, { type: "done" }]);
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/chat",
    expect.objectContaining({
      method: "POST",
      headers: expect.objectContaining({ Authorization: "Bearer chat-key" }),
    }),
  );
});
