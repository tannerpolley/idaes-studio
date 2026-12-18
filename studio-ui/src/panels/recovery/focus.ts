import { setStudio } from "../../state/studioStore";
export function focusUnit(name: string) {
  setStudio({ selectedUnitId: name, selectedArcId: null });
  const node = Array.from(
    document.querySelectorAll<HTMLElement>(".react-flow__node"),
  ).find((n) => n.dataset.id === name);
  node?.focus();
}
