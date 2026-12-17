import { StatusBar } from "./StatusBar";
import { Ribbon } from "./Ribbon";
import { MenuBar } from "./MenuBar";
import { CenterWorkspace } from "./CenterWorkspace";
import { message } from "../utils/engineeringFormat";
import type { ReactNode } from "react";
import { X } from "lucide-react";
import { setStudio, useStudioStore } from "../state/studioStore";
import { TopCommandBar } from "./TopCommandBar";
import { BottomDrawer } from "./BottomDrawer";
import { LeftRail } from "./LeftRail";
import { RightInspector } from "./RightInspector";
import { Slot, type Panels } from "./slots";
export function WorkspaceLayout({
  children,
  panels = {},
}: {
  children: ReactNode;
  panels?: Panels;
}) {
  const { theme, error, connectOpen, ribbonCollapsed, aiDrawerOpen } =
    useStudioStore();
  const ConnectAgent = panels["Connect AI"];
  return (
    <div
      className="workspace"
      data-theme={theme}
      data-ribbon={ribbonCollapsed ? "collapsed" : "expanded"}
    >
      <MenuBar />
      <TopCommandBar />
      <Ribbon />
      <LeftRail panels={panels} />
      <CenterWorkspace panels={panels}>{children}</CenterWorkspace>
      <RightInspector panels={panels} />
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
