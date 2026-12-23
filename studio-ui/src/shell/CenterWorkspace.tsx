import { EconomicsPanel } from "../panels/costing/EconomicsPanel";
import { DynamicsPanel } from "../panels/dynamics/DynamicsPanel";
import type { ReactNode } from "react";
import {
  resultSections,
  setStudio,
  useStudioStore,
} from "../state/studioStore";
import { Slot, type Panels } from "./slots";
import { WorkspaceTabs } from "./WorkspaceTabs";

export function CenterWorkspace({
  children,
  panels,
}: {
  children: ReactNode;
  panels: Panels;
}) {
  const { activeCenterTab: tab, activeResultSection: section } =
    useStudioStore();
  return (
    <>
      <WorkspaceTabs />
      <main className="center">
        <div
          className="center-panel"
          role="tabpanel"
          aria-label="Economics &amp; TEA"
          hidden={tab !== "economics"}
        >
          <EconomicsPanel active={tab === "economics"} />
        </div>
        <div
          className="center-panel"
          role="tabpanel"
          aria-label="Flowsheet"
          hidden={tab !== "Flowsheet"}
        >
          {children}
        </div>
        {tab !== "Flowsheet" && tab !== "economics" && (
          <div className="center-panel" role="tabpanel" aria-label={tab}>
            {tab === "Dynamics" ? (
              <DynamicsPanel />
            ) : tab === "Results & Reports" ? (
              <>
                <nav aria-label="Results sections">
                  {resultSections.map((name) => (
                    <button
                      key={name}
                      aria-pressed={name === section}
                      onClick={() => setStudio({ activeResultSection: name })}
                    >
                      {name}
                    </button>
                  ))}
                </nav>
                <Slot
                  panels={panels}
                  name={section === "Convergence" ? "Solver" : section}
                />
              </>
            ) : (
              <Slot panels={panels} name={tab} />
            )}
          </div>
        )}
      </main>
    </>
  );
}
