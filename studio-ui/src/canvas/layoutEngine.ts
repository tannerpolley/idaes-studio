import { computeLayout, type Layout } from "./computeLayout";
import type { Graph } from "./graph";
export type { Point, Layout } from "./computeLayout";
export function layoutGraph(
  graph: Graph,
  signal?: AbortSignal,
): Promise<Layout> {
  if (typeof Worker === "undefined") return computeLayout(graph);
  return new Promise((resolve, reject) => {
    const worker = new Worker(new URL("./elkWorker.ts", import.meta.url), {
      type: "module",
    });
    function cleanup() {
      worker.terminate();
      signal?.removeEventListener("abort", abort);
    }
    function abort() {
      cleanup();
      reject(new DOMException("Cancelled", "AbortError"));
    }
    signal?.addEventListener("abort", abort);
    worker.onmessage = ({ data }) => {
      cleanup();
      if (data.error) reject(Error(data.error));
      else resolve(data);
    };
    worker.onerror = (e) => {
      cleanup();
      reject(Error(e.message));
    };
    worker.postMessage(graph);
  });
}
