import { useLayoutEffect, useRef, useState } from "react";

export type DockSide = "left" | "right";

export function DockResizer({
  side,
  width,
  commit,
}: {
  side: DockSide;
  width?: number;
  commit: (side: DockSide, width?: number) => void;
}) {
  const handle = useRef<HTMLDivElement>(null);
  const drag = useRef<{
    id: number;
    x: number;
    start: number;
    current: number;
  } | null>(null);
  const left = side === "left";
  const direction = left ? 1 : -1;
  const min = left ? 200 : 280;
  const [bounds, setBounds] = useState({ max: min, defaultWidth: min });

  useLayoutEffect(() => {
    function measure() {
      const styles = getComputedStyle(handle.current!.parentElement!);
      const defaultWidth =
        parseFloat(styles.getPropertyValue(`--dock-${side}-default`)) || min;
      const limit = left
        ? Math.min(480, innerWidth * 0.25)
        : Math.min(640, innerWidth * 0.36);
      setBounds({ max: Math.max(min, limit), defaultWidth });
    }
    measure();
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, [left, min, side]);

  const clamp = (value: number) => Math.min(bounds.max, Math.max(min, value));
  const current = clamp(width ?? bounds.defaultWidth);

  function finish(event: React.PointerEvent) {
    if (drag.current?.id !== event.pointerId) return;
    commit(side, clamp(drag.current.current));
    drag.current = null;
  }

  return (
    <div
      ref={handle}
      className={`dock-resizer ${side}`}
      role="separator"
      aria-orientation="vertical"
      aria-label={`Resize ${side} panel`}
      aria-valuemin={min}
      aria-valuemax={bounds.max}
      aria-valuenow={current}
      tabIndex={0}
      onPointerDown={(event) => {
        if (event.button !== 0 || drag.current) return;
        event.currentTarget.setPointerCapture(event.pointerId);
        drag.current = {
          id: event.pointerId,
          x: event.clientX,
          start: current,
          current,
        };
      }}
      onPointerMove={(event) => {
        const active = drag.current;
        if (!active || active.id !== event.pointerId) return;
        active.current = clamp(
          active.start + direction * (event.clientX - active.x),
        );
        event.currentTarget.parentElement!.style.setProperty(
          `--dock-${side}-user`,
          active.current + "px",
        );
        event.currentTarget.setAttribute(
          "aria-valuenow",
          String(active.current),
        );
      }}
      onPointerUp={finish}
      onPointerCancel={finish}
      onDoubleClick={() => commit(side)}
      onKeyDown={(event) => {
        switch (event.key) {
          case "ArrowLeft":
            commit(side, clamp(current - direction * 16));
            break;
          case "ArrowRight":
            commit(side, clamp(current + direction * 16));
            break;
          case "Home":
            commit(side, min);
            break;
          case "End":
            commit(side, bounds.max);
            break;
          case "Enter":
            commit(side);
            break;
          default:
            return;
        }
        event.preventDefault();
      }}
    />
  );
}
