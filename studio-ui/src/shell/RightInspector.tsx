import { SlidersHorizontal } from "lucide-react";
import { rightTabs, setStudio, useStudioStore } from "../state/studioStore";
import { Slot, type Panels } from "./slots";
export function RightInspector({ panels }: { panels: Panels }) {
  const { selectedUnitId, selectedArcId, activeRightTab } = useStudioStore();
  return (
    <aside className="inspector">
      <header>
        <SlidersHorizontal />
        {selectedUnitId ?? selectedArcId?.replace(/^fs\./, "") ?? "Flowsheet"}
      </header>
      <nav aria-label="Inspector">
        {rightTabs.map((tab) => (
          <button
            key={tab}
            aria-pressed={activeRightTab === tab}
            onClick={() => setStudio({ activeRightTab: tab })}
          >
            {tab}
          </button>
        ))}
      </nav>
      <Slot name={activeRightTab} panels={panels} />
    </aside>
  );
}
