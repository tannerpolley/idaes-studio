import BuildPlanCard from "./build/BuildPlanCard";
import { setStudio, useStudioStore } from "../state/studioStore";
import "./build/build.css";
import {
  toolLabel,
  label,
  message as readable,
} from "../utils/engineeringFormat";
import { useEffect, useRef } from "react";
import { create } from "zustand";
import { api } from "../api/http";
import type { JsonValue } from "../api/contracts";
function resultText(value: JsonValue): string {
  if (Array.isArray(value)) return value.map(resultText).join("\n");
  if (value && typeof value === "object")
    return Object.entries(value)
      .map(([key, item]) => label(key) + " · " + resultText(item))
      .join("\n");
  if (typeof value === "boolean") return value ? "Yes" : "No";
  return value == null ? "—" : readable(String(value));
}
type Line = {
  role: "user" | "assistant" | "tool" | "error";
  content: string;
  id?: string;
  result?: string;
};
const useChat = create(() => ({
  lines: [] as Line[],
  provider: "anthropic",
  model: "",
  message: "",
  busy: false,
}));
const set = useChat.setState;
async function send() {
  const { message, model, provider, lines, busy } = useChat.getState();
  if (!message.trim() || busy) return;
  const history = lines.filter(
    (l) => l.role === "user" || l.role === "assistant",
  );
  const next: Line[] = [...lines, { role: "user", content: message }];
  set({ lines: [...next], message: "", busy: true });
  try {
    for await (const event of api.chat({
      message,
      provider,
      model: model.trim() || undefined,
      messages: history,
    })) {
      const last = next.at(-1);
      if (event.type === "delta") {
        if (last?.role === "assistant")
          next[next.length - 1] = {
            ...last,
            content: last.content + event.text,
          };
        else next.push({ role: "assistant", content: event.text });
      } else if (event.type === "tool_call")
        next.push({ role: "tool", content: event.name, id: event.call_id });
      else if (event.type === "tool_result") {
        const i = next.findIndex((l) => l.id === event.call_id);
        if (i >= 0)
          next[i] = {
            ...next[i],
            result: resultText(event.result),
          };
      } else if (event.type === "error")
        next.push({ role: "error", content: event.error.message });
      set({ lines: [...next] });
    }
  } catch {
    set({
      lines: [
        ...next,
        { role: "error", content: "Could not reach the assistant. Try again." },
      ],
    });
  } finally {
    set({ busy: false });
  }
}
export default function ChatDrawer() {
  const mode = useStudioStore((s) => s.aiMode);
  const { lines, message, busy, model, provider } = useChat();
  const log = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (log.current) log.current.scrollTop = log.current.scrollHeight;
  }, [lines, mode]);
  return (
    <div className="sp chat">
      <div className="assistant-modes">
        <button
          aria-pressed={mode === "build"}
          onClick={() => setStudio({ aiMode: "build" })}
        >
          Build with AI
        </button>
        <button
          aria-pressed={mode === "ask"}
          onClick={() => setStudio({ aiMode: "ask" })}
        >
          Ask
        </button>
        <button
          className="assistant-close"
          aria-label="Close AI Assistant"
          onClick={() => setStudio({ aiDrawerOpen: false })}
        >
          ×
        </button>
      </div>
      {mode === "build" ? (
        <BuildPlanCard />
      ) : (
        <>
          <div className="line">
            <select
              aria-label="Provider"
              disabled={busy}
              value={provider}
              onChange={(e) => set({ provider: e.target.value })}
            >
              <option value="anthropic">Anthropic</option>
              <option value="openai">OpenAI compatible</option>
              <option value="local">Local model</option>
            </select>
            <input
              aria-label="Model"
              placeholder="Default model"
              disabled={busy}
              value={model}
              onChange={(e) => set({ model: e.target.value })}
            />
          </div>
          <div role="log" ref={log}>
            <small>
              Configure your provider key or local model on the Studio server.
            </small>
            {lines.map((l, i) =>
              l.role === "tool" ? (
                <details key={i}>
                  <summary className="tag">{toolLabel(l.content)}</summary>
                  <pre>{l.result ?? "Awaiting result"}</pre>
                </details>
              ) : (
                <div key={i} className={l.role === "error" ? "oc" : ""}>
                  <strong>
                    {l.role === "assistant" ? "AI Assistant" : label(l.role)}
                  </strong>{" "}
                  {l.role === "user" ? l.content : readable(l.content)}
                </div>
              ),
            )}
          </div>
          <form
            className="line"
            onSubmit={(e) => {
              e.preventDefault();
              void send();
            }}
          >
            <input
              placeholder="Ask about this flowsheet"
              aria-label="Message"
              value={message}
              onChange={(e) => set({ message: e.target.value })}
            />
            <button disabled={busy || !message.trim()}>
              {busy ? "Streaming…" : "Send"}
            </button>
          </form>
        </>
      )}
    </div>
  );
}
