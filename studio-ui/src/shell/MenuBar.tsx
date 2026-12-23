import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { sessionToken } from "../api/http";
import { categories } from "../utils/catalogNames";
import {
  isEmptyFlowsheet,
  isLocked,
  menus,
  setInspectorOpen,
  setStudio,
  showError,
  useStudioStore,
  type StudioState,
} from "../state/studioStore";
import * as commands from "../state/commands";
import { setRibbonCollapsed } from "./chrome";
import { CommandSearch, type Command } from "./CommandSearch";
import { SystemSelect } from "./StatusBar";
import { workspaceViews } from "./WorkspaceTabs";
import "./shell.css";

/** Nothing to solve without equipment, and nothing may run while locked. */
export const cannotRun = (s: StudioState) =>
  isLocked(s) || isEmptyFlowsheet(s.projection);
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
async function exportScript() {
  const result = await fetch("/api/export", {
    method: "POST",
    headers: {
      Authorization: "Bearer " + sessionToken(),
      "Content-Type": "application/json",
    },
    body: "{}",
  });
  if (!result.ok) throw Error("Could not export the model script");
}
const shortcuts = [
  ["Undo", "Ctrl+Z"],
  ["Redo", "Ctrl+Y / Ctrl+Shift+Z"],
  ["Solve Flowsheet", "F5"],
  ["Delete Selection", "Delete"],
  ["Save Snapshot", "Ctrl+S"],
  ["Jump To…", "Ctrl+K"],
  ["Keyboard Shortcuts", "?"],
];
type Item = [string, () => unknown, boolean?];
const editable =
  "input,select,textarea,[contenteditable]:not([contenteditable=false])";
const enabledItems = '[role="menu"] [role="menuitem"]:enabled';
export function MenuBar() {
  const s = useStudioStore(),
    { openMenu } = s;
  const busy = isLocked(s);
  const noRun = cannotRun(s);
  const [dialog, show] = useState("");
  const [tabStop, setTabStop] = useState<(typeof menus)[number]>(menus[0]);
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
      const state = useStudioStore.getState();
      const k = e.key.toLowerCase();
      const blocked =
        !!dialog || e.repeat || !!document.querySelector("dialog[open]");
      const modifier = e.ctrlKey || e.metaKey;
      // These two work from inside a field, and must never reach the browser.
      if (modifier && !e.shiftKey && !e.altKey && (k === "s" || k === "k")) {
        e.preventDefault();
        if (k === "k") {
          if (blocked) return;
          close();
          show("Jump To");
        } else if (!e.repeat && !isLocked(state))
          runAction(() => commands.saveSnapshot());
        return;
      }
      if (
        blocked ||
        e.defaultPrevented ||
        [e.target, document.activeElement].some(
          (t) => t instanceof Element && t.closest(editable),
        )
      )
        return;
      if (e.key === "?" && !modifier && !e.altKey) {
        e.preventDefault();
        close();
        show("Keyboard Shortcuts");
        return;
      }
      const history = modifier && (k === "y" || k === "z");
      if (!history && k !== "f5" && k !== "delete") return;
      e.preventDefault();
      if (k === "f5" ? cannotRun(state) : isLocked(state)) return;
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
  const views = workspaceViews(s);
  const items: Record<(typeof menus)[number], Item[]> = {
    File: [
      ["Open Example…", () => setStudio({ activeCenterTab: "Examples" })],
      ["Save Snapshot", () => commands.saveSnapshot(), busy],
      ["Snapshots…", () => rail("Snapshots")],
      ["Project Files…", () => rail("Project Files")],
      ["Reload Workspace", commands.reloadWorkspace, busy],
      [
        "Export Model Script",
        async () => {
          await exportScript();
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
      ["Solve Flowsheet", commands.solve, noRun],
      ["Initialize", () => commands.initialize(), noRun],
      ["Stop", commands.cancel, !s.activeJob],
      ["Run Diagnostics", () => commands.runDiagnostics(), busy],
    ],
    Tools: [
      ["Jump To…", () => show("Jump To")],
      ["Unit System", () => show("Unit System")],
      ["Build with AI", () => assistant("build")],
      ["Connect External Assistant", () => setStudio({ connectOpen: true })],
    ],
    View: [
      ...views.map(({ tab, title }): Item => [
        title,
        () => setStudio({ activeCenterTab: tab }),
      ]),
      [
        s.ribbonCollapsed ? "Expand Ribbon" : "Collapse Ribbon",
        () => setRibbonCollapsed(!s.ribbonCollapsed),
      ],
      ["Equipment Palette", () => palette()],
      [
        s.inspectorOpen ? "Hide Inspector" : "Show Inspector",
        () => setInspectorOpen(!s.inspectorOpen),
      ],
      [
        "Energy Streams",
        () => setStudio({ showEnergyStreams: !s.showEnergyStreams }),
      ],
      ["Console", () => setStudio({ bottomDrawerOpen: !s.bottomDrawerOpen })],
      [
        s.theme === "dark" ? "Light Theme" : "Dark Theme",
        () => commands.toggleTheme(),
      ],
    ],
    Help: ["Keyboard Shortcuts", "About IDAES Studio"].map((t) => [
      t,
      () => show(t),
    ]),
  };
  const jumps: Command[] = [
    ...views.map(({ tab, title }): Command => ({
      group: "Views",
      title,
      run: () => setStudio({ activeCenterTab: tab }),
    })),
    ...[
      ...menus.flatMap((menu) =>
        items[menu]
          .filter(
            ([title]) =>
              title !== "Jump To…" && !views.some((v) => v.title === title),
          )
          .map(([title, run, disabled]) => ({
            title: menu === "Insert" ? "Insert " + title : title,
            hint: shortcuts.find(([name]) => name === title)?.[1],
            run,
            disabled,
          })),
      ),
      { title: "Zoom to Fit", run: () => commands.requestCanvas("fit") },
      {
        title: "Auto Arrange",
        run: () => commands.requestCanvas("layout"),
        disabled: busy,
      },
    ].map((command): Command => ({ group: "Commands", ...command })),
  ];

  const trigger = (name: string) =>
    bar.current?.querySelector<HTMLElement>(`[data-menu="${name}"]`);
  function open(name: (typeof menus)[number], end: "first" | "last") {
    flushSync(() => setStudio({ openMenu: name }));
    const entries = bar.current!.querySelectorAll<HTMLElement>(enabledItems);
    (
      entries[end === "first" ? 0 : entries.length - 1] ?? trigger(name)
    )?.focus();
  }
  function navigate(e: React.KeyboardEvent) {
    const inMenu = !!(e.target as Element).closest('[role="menu"]');
    const name =
      openMenu ??
      menus.find((menu) => trigger(menu) === document.activeElement);
    if (!name) return;
    const at = menus.indexOf(name);
    const neighbour = (step: number) =>
      menus[(at + step + menus.length) % menus.length];
    const entries = Array.from(
      bar.current!.querySelectorAll<HTMLElement>(enabledItems),
    );
    const item = entries.indexOf(document.activeElement as HTMLElement);
    switch (e.key) {
      case "ArrowLeft":
      case "ArrowRight": {
        const next = neighbour(e.key === "ArrowLeft" ? -1 : 1);
        if (openMenu) open(next, "first");
        else trigger(next)?.focus();
        break;
      }
      case "ArrowDown":
        if (inMenu) entries[(item + 1) % entries.length]?.focus();
        else open(name, "first");
        break;
      case "ArrowUp":
        if (inMenu) entries.at(item - 1)?.focus();
        else open(name, "last");
        break;
      case "Home":
      case "End":
        if (inMenu) entries.at(e.key === "Home" ? 0 : -1)?.focus();
        else trigger(menus.at(e.key === "Home" ? 0 : -1)!)?.focus();
        break;
      case "Escape":
        if (!openMenu) return;
        trigger(name)?.focus();
        close();
        break;
      case "Tab":
        // Leave the bar from its trigger, not from a menu about to unmount.
        if (openMenu) {
          trigger(name)?.focus();
          close();
        }
        return;
      default:
        return;
    }
    e.preventDefault();
  }
  return (
    <>
      <nav role="menubar" className="menubar" ref={bar} onKeyDown={navigate}>
        {menus.map((name) => (
          <div key={name}>
            <button
              role="menuitem"
              data-menu={name}
              tabIndex={name === tabStop ? 0 : -1}
              onFocus={() => setTabStop(name)}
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
                    tabIndex={-1}
                    key={title}
                    aria-label={title}
                    disabled={disabled}
                    onClick={() => {
                      trigger(name)?.focus();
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
      {dialog === "Jump To" && (
        <CommandSearch commands={jumps} onClose={() => show("")} />
      )}
      {dialog && dialog !== "Jump To" && (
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
