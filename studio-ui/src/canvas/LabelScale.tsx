import { useLayoutEffect, type RefObject } from "react";
import { useViewport } from "@xyflow/react";

export const lowZoom = 0.5;
export function labelScale(zoom: number) {
  return Math.min(2.2, Math.max(1, 0.86 / zoom));
}

// Centre of a heat label below its node's top. Captions grow with the label
// scale, so this clears a two-line caption at every zoom.
export function heatDrop(zoom: number) {
  return Math.round(25 + 52.2 * labelScale(zoom));
}

// Subscribes to the viewport on its own so panning never re-renders the canvas.
export function LabelScale({
  canvas,
}: {
  canvas: RefObject<HTMLElement | null>;
}) {
  const { zoom } = useViewport();
  useLayoutEffect(() => {
    const root = canvas.current;
    if (!root) return;
    root.style.setProperty("--label-scale", labelScale(zoom).toFixed(3));
    root.style.setProperty("--heat-drop", heatDrop(zoom) + "px");
    // Ports are 20 units wide. Keep the pointer target at 16 px or more.
    root.style.setProperty(
      "--port-hit",
      Math.max(20, 16 / zoom).toFixed(1) + "px",
    );
    root.dataset.zoomLow = String(zoom < lowZoom);
  }, [canvas, zoom]);
  return null;
}
