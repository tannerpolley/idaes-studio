import { recordActivity } from "./panels/ActivityFeed";
import { useEffect } from "react";
import { api } from "./api/http";
import { connectWs } from "./api/ws";
import { FlowsheetCanvas } from "./canvas/FlowsheetCanvas";
import { WorkspaceLayout } from "./shell/WorkspaceLayout";
import type { Panels } from "./shell/slots";
import {
  applyWsEvent,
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
  useEffect(() => {
    let timer: number;
    const sync = async () => {
      await Promise.all([
        refreshModel(),
        api.status().then((status) =>
          setStudio((s) => ({
            activeJob:
              status.active_job === undefined ? s.activeJob : status.active_job,
            mcpClient:
              status.mcp_clients === undefined
                ? s.mcpClient
                : (status.mcp_clients[0] ?? null),
          })),
        ),
      ]);
    };
    const close = connectWs(
      (event) => {
        recordActivity(event);
        setStudio((s) => applyWsEvent(s, event));
        if (event.actor.toLowerCase().startsWith("mcp:")) {
          clearTimeout(timer);
          timer = window.setTimeout(
            () => setStudio({ recentMcpEditUnitIds: [], mcpClient: null }),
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
      close();
    };
  }, []);
  return (
    <WorkspaceLayout panels={panels}>
      <FlowsheetCanvas />
    </WorkspaceLayout>
  );
}
