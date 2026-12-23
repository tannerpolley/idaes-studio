import { flushSync } from "react-dom";
import { api } from "../api/http";
import * as commands from "./commands";
import {
  refreshModel,
  refreshStatus,
  setStudio,
  useStudioStore,
} from "./studioStore";

export async function loadExample(id: string) {
  if (useStudioStore.getState().pendingAction) return undefined;
  setStudio({ pendingAction: "Loading example…" });
  try {
    const result = await api.loadExample(id);
    await Promise.all([
      refreshModel(),
      refreshStatus(),
      commands.refreshManifest(),
    ]);
    // Commit the new flowsheet and consume layout before fit replaces it.
    flushSync(() => {
      setStudio({
        activeCenterTab: "Flowsheet",
        selectedUnitId: null,
        selectedArcId: null,
        selectedEnergyId: null,
        multiSelection: null,
        paretoPreviewSnapshot: null,
        iterations: [],
        specDrafts: {},
        lastSolve: null,
        notice: null,
        error: null,
        errorAction: null,
        solveStatus: result.solved ? "converged" : null,
        resultsRev: result.solved ? result.rev : null,
        restoredSnapshot: null,
      });
      if (result.needs_layout) commands.requestCanvas("layout");
    });
    commands.requestCanvas("fit");
    return result;
  } finally {
    setStudio({ pendingAction: null });
  }
}
