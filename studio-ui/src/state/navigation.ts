import {
  openResults,
  reloadWorkspace,
  showEquation,
  showVariable,
} from "./commands";
import {
  setStudio,
  showError,
  type NoticeAction,
  type StudioState,
} from "./studioStore";

function focusUnitNode(name: string) {
  if (typeof document === "undefined") return;
  const node = Array.from(
    document.querySelectorAll<HTMLElement>(".react-flow__node"),
  ).find((n) => n.dataset.id === name);
  node?.focus();
}

export function focusUnit(name: string) {
  setStudio({
    activeCenterTab: "Flowsheet",
    selectedUnitId: name,
    selectedArcId: null,
    selectedEnergyId: null,
    inspectorOpen: true,
    activeRightTab: "Calculation Parameters",
  });
  focusUnitNode(name);
  if (typeof requestAnimationFrame === "function") {
    requestAnimationFrame(() => focusUnitNode(name));
  }
}

export function focusStream(name: string) {
  setStudio({
    activeCenterTab: "Flowsheet",
    selectedArcId: name,
    selectedUnitId: null,
    selectedEnergyId: null,
    inspectorOpen: true,
    activeRightTab: "Inlet / Outlet Streams",
  });
}

export const snapshotsOpen = (s: StudioState) =>
  s.leftRailOpen && s.leftRailTab === "Snapshots";

/** Opens the saved snapshots and moves focus into them. */
export function openSnapshots() {
  setStudio({ leftRailOpen: true, leftRailTab: "Snapshots" });
  requestAnimationFrame(() =>
    document.querySelector<HTMLElement>(".sp.snapshots input")?.focus(),
  );
}

export function openRef(ref: {
  kind: "variable" | "equation";
  name: string;
}) {
  if (ref.kind === "variable") {
    showVariable(ref.name);
  } else {
    showEquation(ref.name);
  }
}

export function runNoticeAction(action: NoticeAction) {
  switch (action) {
    case "diagnostics":
      openResults("Diagnostics");
      break;
    case "thermodynamics":
      setStudio({ activeCenterTab: "Compounds & Thermodynamics" });
      break;
    case "files":
      setStudio({ leftRailOpen: true, leftRailTab: "Project Files" });
      break;
    case "reload":
      void reloadWorkspace().catch(showError);
      break;
  }
}
