import {
  setStudio,
  useStudioStore,
  type StudioState,
} from "../state/studioStore";

/** App.tsx reads these on load, so a saved choice beats the responsive default. */
function save(key: string, value: boolean) {
  try {
    localStorage.setItem(key, String(value));
  } catch {
    // Keep the current session usable when storage is disabled.
  }
}

export function setRibbonCollapsed(ribbonCollapsed: boolean) {
  if (ribbonCollapsed !== useStudioStore.getState().ribbonCollapsed)
    save("studio.ribbonCollapsed", ribbonCollapsed);
  setStudio({ ribbonCollapsed });
}

export function setLeftRailOpen(
  leftRailOpen: boolean,
  leftRailTab = useStudioStore.getState().leftRailTab,
) {
  save("studio.leftRailOpen", leftRailOpen);
  setStudio({ leftRailOpen, leftRailTab });
}

const fullWidthViews: StudioState["activeCenterTab"][] = [
  "Examples",
  "Compounds & Thermodynamics",
  "economics",
];
/** These views use the whole window; the inspector has nothing to show there. */
export const isFullWidth = (s: StudioState) =>
  fullWidthViews.includes(s.activeCenterTab);
