import type { ComponentType } from "react";
import { bottomTabs, leftTabs, rightTabs } from "../state/studioStore";
type SlotName =
  | (typeof bottomTabs)[number]
  | (typeof leftTabs)[number]
  | (typeof rightTabs)[number]
  | "Connect Agent";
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
