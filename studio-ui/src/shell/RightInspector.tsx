import { SlidersHorizontal } from "lucide-react";
import { rightTabs, setStudio, useStudioStore } from "../state/studioStore";
import { Slot, type Panels } from "./slots";
export function RightInspector({ panels }: { panels: Panels }) {
  const { selectedUnitId, selectedArcId, activeRightTab } = useStudioStore();
  return (
    <aside className="inspector">
      <header>
        <SlidersHorizontal />
        {selectedUnitId ?? selectedArcId ?? "Flowsheet"}
      </header>
      <nav>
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
