import type { ComponentType } from "react";
export type SlotName =
  | "Palette"
  | "Project Files"
  | "Snapshots"
  | "Specifications"
  | "Streams"
  | "Equations"
  | "Variables"
  | "Diagnostics"
  | "Optimization"
  | "Solver"
  | "Activity"
  | "Chat"
  | "Connect AI"
  | "General"
  | "Connections"
  | "Calculation Parameters"
  | "Inlet / Outlet Streams"
  | "Thermal & Results"
  | "Compounds & Thermodynamics"
  | "Stream Table"
  | "Examples"
  | "Summary Report";
export type Panels = Partial<Record<SlotName, ComponentType>>;
export function Slot({ panels, name }: { panels: Panels; name: SlotName }) {
  const Component = panels[name];
  return (
    <div className="slot">
      {Component ? (
        <Component />
      ) : (
        <p className="placeholder">{name} panel unavailable</p>
      )}
    </div>
  );
}
