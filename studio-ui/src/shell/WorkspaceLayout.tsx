import { StatusBar } from "./StatusBar";
import { Ribbon } from "./Ribbon";
import { MenuBar } from "./MenuBar";
import { CenterWorkspace } from "./CenterWorkspace";
import { message } from "../utils/engineeringFormat";
import { useState, type CSSProperties, type ReactNode } from "react";
import { DockResizer, type DockSide } from "./DockResizer";
import { X } from "lucide-react";
import { setStudio, useStudioStore } from "../state/studioStore";
import { TopCommandBar } from "./TopCommandBar";
import { BottomDrawer } from "./BottomDrawer";
import { LeftRail } from "./LeftRail";
import { RightInspector } from "./RightInspector";
import { Slot, type Panels } from "./slots";

const storageKey = "studio.dockWidths";
type DockWidths = Partial<Record<DockSide, number>>;

function loadWidths(): DockWidths {
  const widths: DockWidths = {};
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey) ?? "{}");
    for (const side of ["left", "right"] as const) {
      if (Number.isFinite(saved?.[side])) widths[side] = saved[side];
    }
  } catch {
    // Storage may be unavailable or contain invalid data.
  }
  return widths;
}

export function WorkspaceLayout({
  children,
  panels = {},
}: {
  children: ReactNode;
  panels?: Panels;
}) {
  const {
    theme,
    error,
    connectOpen,
    ribbonCollapsed,
    aiDrawerOpen,
    leftRailOpen,
  } = useStudioStore();
  const [widths, setWidths] = useState(loadWidths);
  function commit(side: DockSide, width?: number) {
    const next = { ...widths, [side]: width };
    setWidths(next);
    try {
      if (next.left == null && next.right == null)
        localStorage.removeItem(storageKey);
      else localStorage.setItem(storageKey, JSON.stringify(next));
    } catch {
      // Keep the current session resizable when storage is disabled.
    }
  }
  const ConnectAgent = panels["Connect AI"];
  return (
    <div
      className="workspace"
      style={
        {
          "--dock-left-user":
            widths.left != null ? widths.left + "px" : undefined,
          "--dock-right-user":
            widths.right != null ? widths.right + "px" : undefined,
        } as CSSProperties
      }
      data-theme={theme}
      data-ribbon={ribbonCollapsed ? "collapsed" : "expanded"}
    >
      <MenuBar />
      <TopCommandBar />
      <Ribbon />
      <LeftRail panels={panels} />
      {leftRailOpen && (
        <DockResizer side="left" width={widths.left} commit={commit} />
      )}
      <CenterWorkspace panels={panels}>{children}</CenterWorkspace>
      <RightInspector panels={panels} />
      <DockResizer side="right" width={widths.right} commit={commit} />
      <BottomDrawer panels={panels} />
      <StatusBar />
      {aiDrawerOpen && (
        <aside className="ai-drawer" aria-label="AI Assistant">
          <Slot name="Chat" panels={panels} />
        </aside>
      )}
      {error && (
        <div className="error" role="alert">
          {message(error)}
          <button
            aria-label="Dismiss"
            onClick={() => setStudio({ error: null })}
          >
            <X />
          </button>
        </div>
      )}
      {connectOpen &&
        (ConnectAgent ? (
          <ConnectAgent />
        ) : (
          <div className="error">
            Connect AI panel unavailable
            <button
              aria-label="Close"
              onClick={() => setStudio({ connectOpen: false })}
            >
              <X />
            </button>
          </div>
        ))}
    </div>
  );
}
