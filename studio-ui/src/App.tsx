import { recordActivity } from "./panels/ActivityFeed";
import { useEffect } from "react";
import {
  refreshManifest,
  retryManifest,
  refreshStatus,
} from "./state/commands";
import { connectWs } from "./api/ws";
import { FlowsheetCanvas } from "./canvas/FlowsheetCanvas";
import { WorkspaceLayout } from "./shell/WorkspaceLayout";
import type { Panels } from "./shell/slots";
import {
  applyWsEvent,
  scheduleStatus,
  refreshModel,
  setStudio,
  showError,
  useStudioStore,
} from "./state/studioStore";

// S8b exports a default Panels object from src/panels/index.ts.
const registry = import.meta.glob<Panels>("./panels/index.{ts,tsx}", {
  eager: true,
  import: "default",
});
function readSavedBool(key: string): boolean | null {
  try {
    const value = localStorage.getItem(key);
    if (value === "true" || value === "1") return true;
    if (value === "false" || value === "0") return false;
  } catch {
    // Ignore storage failures.
  }
  return null;
}

function readSavedTheme(): "light" | "dark" | null {
  try {
    const value = localStorage.getItem("studio.theme");
    if (value === "light" || value === "dark") return value;
  } catch {
    // Ignore storage failures.
  }
  return null;
}

export default function App({
  panels = Object.values(registry)[0],
}: {
  panels?: Panels;
}) {
  const hash = useStudioStore((s) => s.projection?.struct_hash);
  useEffect(() => {
    if (hash != null) void refreshManifest().catch(showError);
  }, [hash]);
  useEffect(() => {
    const savedTheme = readSavedTheme();
    const savedLeft = readSavedBool("studio.leftRailOpen");
    const savedRibbon = readSavedBool("studio.ribbonCollapsed");
    const savedInspector = readSavedBool("studio.inspectorOpen");
    setStudio({
      ...(savedTheme ? { theme: savedTheme } : {}),
      leftRailOpen: savedLeft ?? window.innerWidth >= 1600,
      ribbonCollapsed: savedRibbon ?? window.innerWidth < 1600,
      ...(savedInspector != null ? { inspectorOpen: savedInspector } : {}),
    });
    let timer: number, highlightTimer: number;
    const sync = async () => {
      // The outcome comes first, so solved values never flash as unsolved.
      if (!useStudioStore.getState().connected) await refreshStatus();
      else scheduleStatus();
      await refreshModel();
    };
    const close = connectWs(
      (event) => {
        recordActivity(event);
        setStudio((s) => applyWsEvent(s, event));
        if (event.type === "solve_finished")
          void retryManifest().catch(showError);
        if (/^(chat|mcp):/i.test(event.actor) && "diff_summary" in event) {
          clearTimeout(highlightTimer);
          highlightTimer = window.setTimeout(
            () => setStudio({ recentMcpEditUnitIds: [] }),
            15000,
          );
        }
        if (event.actor.toLowerCase().startsWith("mcp:")) {
          clearTimeout(timer);
          timer = window.setTimeout(
            () => setStudio({ mcpClient: null }),
            15000,
          );
        }
        return useStudioStore.getState().needsResync;
      },
      sync,
      (connected) => setStudio({ connected }),
      showError,
    );
    void refreshStatus()
      .catch(showError)
      .then(refreshModel)
      .catch(showError);
    return () => {
      clearTimeout(timer);
      clearTimeout(highlightTimer);
      close();
    };
  }, []);
  return (
    <WorkspaceLayout panels={panels}>
      <FlowsheetCanvas />
    </WorkspaceLayout>
  );
}
