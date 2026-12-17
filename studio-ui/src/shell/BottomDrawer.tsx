import { label } from "../utils/engineeringFormat";
import { useState } from "react";
import { ChevronUp, ChevronDown } from "lucide-react";
import { bottomTabs, setStudio, useStudioStore } from "../state/studioStore";
import { Slot, type Panels } from "./slots";
export function BottomDrawer({ panels }: { panels: Panels }) {
  const {
    bottomDrawerOpen: open,
    activeBottomTab,
    activeJob,
    connected,
  } = useStudioStore();
  const [height, resize] = useState(186);
  const adjust = (n: number) =>
    resize(Math.max(100, Math.min(n, innerHeight * 0.55)));
  return (
    <section className="drawer" style={{ height: open ? height : 38 }}>
      {open && (
        <div
          className="resize"
          role="separator"
          aria-label="Drawer height"
          aria-valuenow={height}
          tabIndex={0}
          onPointerDown={(e) => e.currentTarget.setPointerCapture(e.pointerId)}
          onPointerMove={(e) => {
            if (e.currentTarget.hasPointerCapture(e.pointerId))
              adjust(
                e.currentTarget.parentElement!.getBoundingClientRect().bottom -
                  e.clientY,
              );
          }}
          onKeyDown={(e) => {
            if (e.key === "ArrowUp" || e.key === "ArrowDown")
              adjust(height + (e.key === "ArrowUp" ? 12 : -12));
          }}
        />
      )}
      <nav aria-label="Console">
        {bottomTabs.map((tab) => (
          <button
            key={tab}
            aria-pressed={open && tab === activeBottomTab}
            onClick={() =>
              setStudio({ activeBottomTab: tab, bottomDrawerOpen: true })
            }
          >
            {tab}
          </button>
        ))}
        <small>
          {activeJob?.stage
            ? label(activeJob.stage)
            : connected
              ? "Connected"
              : "Disconnected"}
        </small>
        <button
          aria-label="Toggle bottom drawer"
          onClick={() => setStudio({ bottomDrawerOpen: !open })}
        >
          {open ? <ChevronDown /> : <ChevronUp />}
        </button>
      </nav>
      {open && <Slot panels={panels} name={activeBottomTab} />}
    </section>
  );
}
