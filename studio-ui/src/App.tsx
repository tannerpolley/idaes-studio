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
    setStudio({ leftRailOpen: window.innerWidth >= 1280 });
    let timer: number, highlightTimer: number;
    const sync = async () => {
      await refreshModel();
      if (!useStudioStore.getState().connected) await refreshStatus();
      else scheduleStatus();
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
    void refreshModel().catch(showError);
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
