import { formatStreamName, formatUnitName } from "../utils/engineeringFormat";
import { rightTabs, setStudio, useStudioStore } from "../state/studioStore";
import { requestCanvas } from "../state/commands";
import { energyName } from "../canvas/graph";
import { Slot, type Panels } from "./slots";
export function RightInspector({ panels }: { panels: Panels }) {
  const {
    selectedUnitId,
    selectedArcId,
    selectedEnergyId,
    manifest,
    multiSelection,
    activeJob,
    staleWhileRunning,
    paretoPreviewSnapshot,
    activeRightTab,
  } = useStudioStore();
  if (multiSelection) {
    const { units, arcs, energy } = multiSelection;
    const duties = manifest?.units?.flatMap((u) => u.energy ?? []) ?? [];
    const locked = !!activeJob || staleWhileRunning || !!paretoPreviewSnapshot;
    return (
      <aside className="inspector">
        <header>
          {units.length + arcs.length + energy.length} items selected
        </header>
        <div
          className="slot"
          style={{
            display: "flex",
            flexDirection: "column",
            alignItems: "stretch",
            padding: 8,
          }}
        >
          {units.map((id) => (
            <button
              key={"unit:" + id}
              onClick={() => setStudio({ selectedUnitId: id })}
            >
              {formatUnitName(id)}
            </button>
          ))}
          {arcs.map((id) => (
            <button
              key={"arc:" + id}
              onClick={() =>
                setStudio({
                  selectedArcId: id,
                  activeRightTab: "Inlet / Outlet Streams",
                })
              }
            >
              {formatStreamName(id)}
            </button>
          ))}
          {energy.map((id) => {
            const duty = duties.find((d) => d.id === id);
            return (
              <button
                key={"energy:" + id}
                onClick={() =>
                  setStudio({
                    selectedEnergyId: id,
                    activeRightTab: "Calculation Parameters",
                  })
                }
              >
                {duty
                  ? formatUnitName(duty.unit) + " · " + energyName(duty)
                  : "Energy Stream"}
              </button>
            );
          })}
        </div>
        <nav aria-label="Selection actions">
          <button
            disabled={locked || !(units.length || arcs.length)}
            onClick={() => requestCanvas("delete")}
          >
            Delete Selection
          </button>
          <button onClick={() => setStudio({ multiSelection: null })}>
            Clear Selection
          </button>
        </nav>
      </aside>
    );
  }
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
