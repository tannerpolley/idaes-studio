import { Activity, Blocks, ChartNoAxesCombined, Files, History, X } from "lucide-react";
import { leftTabs, setStudio, useStudioStore } from "../state/studioStore";
import { Slot, type Panels } from "./slots";
const icons = [Blocks, Files, History];
export function LeftRail({ panels }: { panels: Panels }) {
  const { leftRailTab, leftRailOpen, activeCenterTab } = useStudioStore();
  return (
    <aside className="rail">
      <nav>
        {leftTabs.map((tab, i) => {
          const Icon = icons[i];
          return (
            <button
              key={tab}
              title={tab}
              aria-label={tab}
              aria-pressed={leftRailOpen && tab === leftRailTab}
              onClick={() =>
                setStudio({
                  leftRailTab: tab,
                  leftRailOpen: tab !== leftRailTab || !leftRailOpen,
                })
              }
            >
              <Icon />
            </button>
          );
        })}
        <button title="Economics &amp; TEA" aria-label="Economics &amp; TEA"
          aria-pressed={activeCenterTab === "economics"}
          onClick={() => setStudio({ activeCenterTab: "economics" })}><ChartNoAxesCombined /></button>
        <button
          title="Dynamics"
          aria-label="Dynamics"
          aria-pressed={activeCenterTab === "Dynamics"}
          onClick={() => setStudio({ activeCenterTab: "Dynamics" })}
        >
          <Activity />
        </button>
      </nav>
      {leftRailOpen && (
        <section>
          <header>
            {leftRailTab === "Palette" ? "Equipment Palette" : leftRailTab}
            <button
              aria-label="Close drawer"
              onClick={() => setStudio({ leftRailOpen: false })}
            >
              <X />
            </button>
          </header>
          <Slot panels={panels} name={leftRailTab} />
        </section>
      )}
    </aside>
  );
}
