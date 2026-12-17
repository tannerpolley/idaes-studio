import { useEffect, useRef, useState } from "react";
import { api, sessionToken } from "../api/http";
import { categories } from "../utils/catalogNames";
import {
  centerTabs,
  menus,
  refreshModel,
  setStudio,
  showError,
  useStudioStore,
  type StudioState,
} from "../state/studioStore";
import * as commands from "../state/commands";
import { SystemSelect } from "./StatusBar";
import "./shell.css";

export function locked(s: StudioState) {
  return !!(
    s.activeJob ||
    s.staleWhileRunning ||
    s.paretoPreviewSnapshot ||
    !s.projection
  );
}
export function palette(category = "") {
  setStudio({
    leftRailTab: "Palette",
    leftRailOpen: true,
    activeCenterTab: "Flowsheet",
  });
  // The catalog owns its search state. Dispatch a native edit after the dock mounts.
  requestAnimationFrame(() => {
    const input = document.querySelector<HTMLInputElement>(
      '.rail input[aria-label="Search catalog"]',
    );
    if (!input) return;
    Object.getOwnPropertyDescriptor(
      HTMLInputElement.prototype,
      "value",
    )!.set!.call(input, category);
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.focus();
  });
}
export function assistant(aiMode: StudioState["aiMode"]) {
  setStudio({ aiDrawerOpen: true, aiMode });
}
export function runAction(action: () => unknown) {
  try {
    Promise.resolve(action()).catch(showError);
  } catch (error) {
    showError(error);
  }
}
async function projectAction(action: "export" | "reload") {
  const result = await fetch("/api/" + action, {
    method: "POST",
    headers: {
      Authorization: "Bearer " + sessionToken(),
      "Content-Type": "application/json",
    },
    body: "{}",
  });
  if (!result.ok)
    throw Error(
      action === "export"
        ? "Could not export the model script"
        : "Could not reload the workspace",
    );
  if (action === "reload") await refreshModel();
}
const shortcuts = [
  ["Undo", "Ctrl+Z"],
  ["Redo", "Ctrl+Y / Ctrl+Shift+Z"],
  ["Solve Flowsheet", "F5"],
  ["Delete Selection", "Delete"],
];
type Item = [string, () => unknown, boolean?];
export function MenuBar() {
  const s = useStudioStore(),
    { openMenu } = s;
  const busy = locked(s);
  const [dialog, show] = useState("");
  const bar = useRef<HTMLElement>(null);
  const close = () => setStudio({ openMenu: null });
  useEffect(() => {
    function outside(e: Event) {
      if (
        useStudioStore.getState().openMenu &&
        !bar.current?.contains(e.target as Node)
      )
        close();
    }
    function key(e: KeyboardEvent) {
      if (e.key === "Escape") {
        close();
        show("");
        return;
      }
      if (
        dialog ||
        e.defaultPrevented ||
        e.repeat ||
        document.querySelector("dialog[open]") ||
        [e.target, document.activeElement].some(
          (t) =>
            t instanceof Element &&
            t.closest("input,select,textarea,[contenteditable=true]"),
        )
      )
        return;
      const state = useStudioStore.getState();
      const k = e.key.toLowerCase();
      const history = e.ctrlKey && (k === "y" || k === "z");
      if (!history && k !== "f5" && k !== "delete") return;
      e.preventDefault();
      if (locked(state)) return;
      if (history) {
        const redo = k === "y" || e.shiftKey;
        if (redo ? state.redoDepth : state.undoDepth)
          runAction(redo ? commands.redo : commands.undo);
      } else if (k === "f5") runAction(commands.solve);
      else commands.requestCanvas("delete");
    }
    document.addEventListener("keydown", key);
    document.addEventListener("pointerdown", outside);
    document.addEventListener("click", outside);
    return () => {
      document.removeEventListener("keydown", key);
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("click", outside);
    };
  }, [dialog]);
  const rail = (leftRailTab: StudioState["leftRailTab"]) =>
    setStudio({ leftRailOpen: true, leftRailTab });
  const items: Record<(typeof menus)[number], Item[]> = {
    File: [
      ["Open Example…", () => setStudio({ activeCenterTab: "Examples" })],
      [
        "Save Snapshot",
        async () => {
          await api.snapshots({ action: "save" });
          rail("Snapshots");
        },
        busy,
      ],
      ["Snapshots…", () => rail("Snapshots")],
      ["Project Files…", () => rail("Project Files")],
      ["Reload Workspace", () => projectAction("reload"), busy],
      [
        "Export Model Script",
        async () => {
          await projectAction("export");
          show("Model Script Exported");
        },
        busy,
      ],
    ],
    Edit: [
      ["Undo", commands.undo, busy || !s.undoDepth],
      ["Redo", commands.redo, busy || !s.redoDepth],
      ["Delete Selection", () => commands.requestCanvas("delete"), busy],
    ],
    Insert: [
      ["Equipment…", () => palette()],
      ...categories.map((c): Item => [c, () => palette(c)]),
    ],
    Solve: [
      ["Solve Flowsheet", commands.solve, busy],
      ["Initialize", commands.initialize, busy],
      ["Stop", commands.cancel, !s.activeJob],
      ["Run Diagnostics", commands.runDiagnostics, busy],
    ],
    Tools: [
      ["Unit System", () => show("Unit System")],
      ["Build with AI", () => assistant("build")],
      ["Connect External Assistant", () => setStudio({ connectOpen: true })],
    ],
    View: [
      ...centerTabs.map((activeCenterTab): Item => [
        activeCenterTab,
        () => setStudio({ activeCenterTab }),
      ]),
      [
        s.ribbonCollapsed ? "Expand Ribbon" : "Collapse Ribbon",
        () => setStudio({ ribbonCollapsed: !s.ribbonCollapsed }),
      ],
      ["Equipment Palette", () => palette()],
      [
        "Energy Streams",
        () => setStudio({ showEnergyStreams: !s.showEnergyStreams }),
      ],
      ["Console", () => setStudio({ bottomDrawerOpen: !s.bottomDrawerOpen })],
      [
        "Dark Theme",
        () => setStudio({ theme: s.theme === "dark" ? "light" : "dark" }),
      ],
    ],
    Help: ["Keyboard Shortcuts", "About IDAES Studio"].map((t) => [
      t,
      () => show(t),
    ]),
  };
  return (
    <>
      <nav role="menubar" className="menubar" ref={bar}>
        {menus.map((name) => (
          <div key={name}>
            <button
              role="menuitem"
              aria-expanded={openMenu === name}
              aria-haspopup="menu"
              onClick={() =>
                setStudio({ openMenu: openMenu === name ? null : name })
              }
            >
              {name}
            </button>
            {openMenu === name && (
              <div role="menu" aria-label={name}>
                {items[name].map(([title, action, disabled]) => (
                  <button
                    role="menuitem"
                    key={title}
                    aria-label={title}
                    disabled={disabled}
                    onClick={() => {
                      close();
                      runAction(action);
                    }}
                  >
                    {title}
                    <small>{shortcuts.find(([t]) => t === title)?.[1]}</small>
                  </button>
                ))}
              </div>
            )}
          </div>
        ))}
      </nav>
      {dialog && (
        <dialog open className="desktop-dialog" aria-label={dialog}>
          <h3>{dialog}</h3>
          {dialog === "Keyboard Shortcuts" ? (
            shortcuts.map(([name, key]) => (
              <p key={name}>
                {name} <kbd>{key}</kbd>
              </p>
            ))
          ) : dialog === "Unit System" ? (
            <SystemSelect name="Choose unit system" />
          ) : dialog === "Model Script Exported" ? (
            <p>The model script was saved in the project folder.</p>
          ) : (
            <p>IDAES Studio · Process simulation and optimization</p>
          )}
          <button autoFocus onClick={() => show("")}>
            Close
          </button>
        </dialog>
      )}
    </>
  );
}
