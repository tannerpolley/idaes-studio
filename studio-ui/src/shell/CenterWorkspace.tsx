import { DynamicsPanel } from "../panels/dynamics/DynamicsPanel";
import type { ReactNode } from "react";
import {
  centerTabs,
  resultSections,
  setStudio,
  useStudioStore,
} from "../state/studioStore";
import { Slot, type Panels } from "./slots";

export function CenterWorkspace({
  children,
  panels,
}: {
  children: ReactNode;
  panels: Panels;
}) {
  const {
    activeCenterTab: tab,
    activeResultSection: section,
    projection,
  } = useStudioStore();
  return (
    <main className="center">
      <nav role="tablist" aria-label="Workspace">
        {centerTabs
          .filter(
            (name) =>
              name !== "Dynamics" ||
              projection?.mode === "simulate" ||
              tab === "Dynamics",
          )
          .map((name) => (
            <button
              key={name}
              role="tab"
              aria-selected={name === tab}
              onClick={() => setStudio({ activeCenterTab: name })}
            >
              {name}
            </button>
          ))}
      </nav>
      <div
        className="center-panel"
        role="tabpanel"
        aria-label="Flowsheet"
        hidden={tab !== "Flowsheet"}
      >
        {children}
      </div>
      {tab !== "Flowsheet" && (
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
  );
}
