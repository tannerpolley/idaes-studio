import { useState, useEffect, useRef } from "react";
import { api } from "../api/http";
import { setStudio, useStudioStore } from "../state/studioStore";

const server = {
  command: "idaes-studio",
  args: ["mcp-stdio", "--project", "."],
};
const config = JSON.stringify({ mcpServers: { idaes: server } }, null, 2);
const codex =
  '[mcp_servers.idaes]\ncommand = "idaes-studio"\nargs = ["mcp-stdio", "--project", "."]';
export default function ConnectAgentModal() {
  const client = useStudioStore((s) => s.mcpClient);
  const ref = useRef<HTMLDialogElement>(null);
  const [url, set] = useState(location.origin + "/mcp"),
    [status, notice] = useState("");
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal?.();
    api
      .connect()
      .then((r) => set(r.url))
      .catch((e) => notice(String(e)));
  }, []);
  async function copy(text: string) {
    try {
      await navigator.clipboard.writeText(text);
      notice("Copied");
    } catch (e) {
      notice(String(e));
    }
  }
  return (
    <dialog
      open={
        typeof HTMLDialogElement.prototype.showModal !== "function" || undefined
      }
      ref={ref}
      className="sp agent-modal"
      aria-label="Connect Agent"
      onClose={() => setStudio({ connectOpen: false })}
    >
      <div className="line">
        <strong>Connect Agent</strong>
        <button onClick={() => setStudio({ connectOpen: false })}>Close</button>
      </div>
      <p>{client ? "Active · " + client : "No active MCP client"}</p>
      <code>{url}</code> <button onClick={() => copy(url)}>Copy URL</button>
      {[
        ["claude", "Claude Code", ".mcp.json"],
        ["cursor", "Cursor", ".cursor/mcp.json"],
      ].map(([id, label, path]) => (
        <div className="line entry" key={id}>
          <strong>
            {label} · {path}
          </strong>
          <button
            onClick={() =>
              api
                .connect({ client: id })
                .then(() => notice("Wrote " + path))
                .catch((e) => notice(String(e)))
            }
          >
            Write {path}
          </button>
          <button onClick={() => copy(config)}>Copy</button>
        </div>
      ))}
      {[
        ["Codex", codex],
        ["Antigravity", config],
      ].map(([label, text]) => (
        <details key={label}>
          <summary>{label}</summary>
          <pre>{text}</pre>
          <button onClick={() => copy(text)}>Copy {label}</button>
        </details>
      ))}
      <p role="status">{status}</p>
    </dialog>
  );
}
