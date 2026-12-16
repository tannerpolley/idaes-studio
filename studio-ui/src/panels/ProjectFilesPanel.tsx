import { useEffect, useRef, useState } from "react";
import { create } from "zustand";
import { api, sessionToken } from "../api/http";
import {
  setStudio,
  showError,
  useStudioStore,
  visibleProjection,
} from "../state/studioStore";
import { graphOf } from "../canvas/graph";

const useLocation = create(() => ({ path: "flowsheet.yaml", line: 0 }));
export function SourceLink({
  source,
  origin,
}: {
  source?: string | null;
  origin?: string;
}) {
  if (origin !== "code") return null;
  if (!source) return <small>code</small>;
  return (
    <button
      className="jump"
      onClick={() => {
        const [, path, line] = source.match(/^(.*):(\d+)$/) ?? [
          "",
          source,
          "0",
        ];
        useLocation.setState({ path, line: Number(line) });
        setStudio({ leftRailOpen: true, leftRailTab: "Project Files" });
      }}
    >
      code · {source}
    </button>
  );
}
export default function ProjectFilesPanel() {
  const { path, line } = useLocation();
  const model = useStudioStore(visibleProjection),
    selected = useStudioStore((s) => s.selectedUnitId);
  const [files, list] = useState<string[]>([]),
    [code, set] = useState("");
  const mark = useRef<HTMLDivElement>(null);
  useEffect(() => {
    api
      .files()
      .then((r) => list(r.files))
      .catch(showError);
  }, [model?.rev]);
  const file = files.find((f) => path === f || path.endsWith("/" + f));
  useEffect(() => {
    set("");
    if (!file) return;
    const controller = new AbortController();
    fetch("/api/files?path=" + encodeURIComponent(file), {
      headers: { Authorization: "Bearer " + sessionToken() },
      signal: controller.signal,
    })
      .then(async (r) => {
        if (!r.ok) throw Error(await r.text());
        const content = r.headers.get("content-type")?.includes("json")
          ? (await r.json()).content
          : await r.text();
        if (!controller.signal.aborted) set(content ?? "Preview unavailable");
      })
      .catch((e) => {
        if (!controller.signal.aborted) showError(e);
      });
    return () => controller.abort();
  }, [file, model?.rev]);
  useEffect(() => {
    mark.current?.scrollIntoView?.({ block: "center" });
  }, [line, code]);
  return (
    <div className="sp">
      <SourceLink {...graphOf(model).units.find((u) => u.name === selected)} />
      {["", "custom/"].map((prefix) => (
        <div key={prefix}>
          {prefix && <h3>{prefix}</h3>}
          {files
            .filter((f) => (prefix ? f.startsWith(prefix) : !f.includes("/")))
            .map((f) => (
              <button
                key={f}
                aria-pressed={file === f}
                onClick={() => useLocation.setState({ path: f, line: 0 })}
              >
                {f.slice(prefix.length)}
              </button>
            ))}
        </div>
      ))}
      <h3>{file ?? path} · Read only</h3>
      <div className="code-view">
        {code.split("\n").map((s, i) => (
          <div
            key={i}
            ref={line === i + 1 ? mark : null}
            className={line === i + 1 ? "highlight" : ""}
          >
            <span>{i + 1}</span>
            {s}
          </div>
        ))}
      </div>
    </div>
  );
}
