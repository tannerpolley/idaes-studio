import type * as C from "./contracts";

export function sessionToken() {
  const url = new URL(location.href);
  const hash = new URLSearchParams(url.hash.slice(1));
  const token = url.searchParams.get("token") || hash.get("token");
  if (token) {
    sessionStorage.setItem("studio.token", token);
    url.searchParams.delete("token");
    if (hash.has("token")) {
      hash.delete("token");
      url.hash = hash.toString();
    }
    history.replaceState(history.state, "", url);
  }
  return sessionStorage.getItem("studio.token") ?? "";
}
async function request(path: string, body?: unknown, signal?: AbortSignal) {
  const response = await fetch("/api/" + path, {
    signal,
    method: body === undefined ? "GET" : "POST",
    headers: {
      Authorization: "Bearer " + sessionToken(),
      ...(body === undefined ? {} : { "Content-Type": "application/json" }),
    },
    body: JSON.stringify(body),
  });
  if (!response.ok)
    throw new Error(response.status + " " + (await response.text()));
  return response;
}
async function json<T>(path: string, body?: unknown): Promise<T> {
  return (await request(path, body)).json();
}
export interface Status {
  rev: number;
  state_seq: number;
  undo_depth: number;
  redo_depth: number;
  seq?: number;
  active_job?: C.JobProgress | null;
  project?: string;
  mcp_clients?: string[];
  last_finished?: C.SolveFinished | null;
}
export interface ChatRequest {
  message: string;
  model?: string;
  provider?: string;
  messages?: { role: string; content: string }[];
}
async function* chat(
  body: ChatRequest,
  signal?: AbortSignal,
): AsyncGenerator<C.ChatEvent> {
  const stream = (await request("chat", body, signal)).body;
  if (!stream) throw new Error("Missing chat stream");
  const reader = stream.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  try {
    while (true) {
      const { done, value } = await reader.read();
      buffer += done ? "\n\n" : value;
      const blocks = buffer.split(/\r?\n\r?\n/);
      buffer = blocks.pop()!;
      for (const block of blocks) {
        const data = block
          .split(/\r?\n/)
          .filter((l) => l.startsWith("data:"))
          .map((l) => l.slice(5).trimStart())
          .join("\n");
        if (data === "[DONE]") return;
        if (data) yield JSON.parse(data);
      }
      if (done) return;
    }
  } finally {
    await reader.cancel();
  }
}
export const api = {
  examples: () => json<C.ExamplesListOutput>("examples"),
  examplePreview: async (id: string): Promise<Blob> =>
    (await request(`examples/${encodeURIComponent(id)}/preview`)).blob(),
  loadExample: (id: string) =>
    json<C.LoadExampleOutput>("examples/load", {
      id,
    } satisfies C.LoadExampleInput),
  status: () => json<Status>("status"),
  model: () => json<C.ModelProjection>("model"),
  patch: (body: C.PatchRequest) => json<C.PatchResult>("patch", body),
  inspect: (body: C.InspectModelInput = {}) =>
    json<C.InspectModelOutput>("inspect", body),
  diagnostics: (body: C.RunDiagnosticsInput = {}) =>
    json<C.RunDiagnosticsOutput>("diagnostics", body),
  initialize: (body: C.InitializeFlowsheetInput = {}) =>
    json<C.InitializeFlowsheetOutput>("initialize", body),
  solve: (body: C.SolveFlowsheetInput = {}) =>
    json<C.SolveFlowsheetOutput>("solve", body),
  cancel: (job_id: string) => json<C.CancelJobOutput>("cancel", { job_id }),
  snapshots: (body: C.SnapshotManageInput) =>
    json<C.SnapshotManageOutput>("snapshots", body),
  catalog: (body: C.CatalogSearchInput = {}) =>
    json<C.CatalogSearchOutput>("catalog", body),
  files: () => json<{ files: string[] }>("files"),
  connect: (body?: { client: string }) =>
    json<{ url: string; config?: C.JsonValue }>("connect", body),
  undo: () => json<C.PatchResult>("undo", {}),
  manifest: () => json<C.StudioManifest>("manifest"),
  redo: () => json<C.PatchResult>("redo", {}),
  plan: (body: C.PlanRequest) => json<C.PlanResponse>("chat/plan", body),
  previewPlan: (body: C.BuildRequest) =>
    json<C.PatchResult>("chat/plan/preview", body),
  build: (body: C.BuildRequest) => json<C.PatchResult>("chat/build", body),
  chat,
};
