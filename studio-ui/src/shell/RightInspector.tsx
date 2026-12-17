import { formatStreamName, formatUnitName } from "../utils/engineeringFormat";
import { rightTabs, setStudio, useStudioStore } from "../state/studioStore";
import { Slot, type Panels } from "./slots";
export function RightInspector({ panels }: { panels: Panels }) {
  const {
    selectedUnitId,
    selectedArcId,
    selectedEnergyId,
    manifest,
    activeRightTab,
  } = useStudioStore();
  const energy =
    selectedEnergyId &&
    manifest?.units
      ?.flatMap((unit) => unit.energy ?? [])
      .find((e) => e.id === selectedEnergyId);
  return (
    <aside className="inspector">
      <header>
        {selectedUnitId
          ? formatUnitName(selectedUnitId)
          : selectedArcId
            ? formatStreamName(selectedArcId)
            : energy
              ? formatUnitName(energy.unit) +
                " · " +
                (energy.kind === "heat" ? "Heat Duty" : "Shaft Work")
              : "Flowsheet"}
      </header>
      <nav aria-label="Property Editor">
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
