import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { WorkspaceLayout } from "../../shell/WorkspaceLayout";
import { initialState, setStudio } from "../../state/studioStore";

const key = "studio.dockWidths";
function mount(open = true) {
  vi.stubGlobal("innerWidth", 1600);
  setStudio({ leftRailOpen: open });
  const view = render(<WorkspaceLayout>{null}</WorkspaceLayout>);
  return view.container.querySelector<HTMLElement>(".workspace")!;
}
function divider(side: string) {
  return screen.getByRole("separator", { name: "Resize " + side + " panel" });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.removeItem(key);
  setStudio(initialState, true);
});

it("previews both drags, captures the pointer and saves only on release or cancellation", () => {
  localStorage.setItem(key, JSON.stringify({ left: 250, right: 350 }));
  const workspace = mount();
  for (const [side, delta, preview, limit] of [
    ["left", 40, 290, 400],
    ["right", 40, 310, 280],
  ] as const) {
    const handle = divider(side);
    handle.setPointerCapture = vi.fn();
    const pointer = { pointerId: 7, button: 0, clientX: 100 };
    fireEvent.pointerDown(handle, pointer);
    expect(handle.setPointerCapture).toHaveBeenCalledWith(7);
    fireEvent.pointerMove(handle, { ...pointer, clientX: 100 + delta });
    const variable = "--dock-" + side + "-user";
    expect(workspace.style.getPropertyValue(variable)).toBe(preview + "px");
    expect(handle.getAttribute("aria-valuenow")).toBe(String(preview));
    expect(JSON.parse(localStorage.getItem(key)!)[side]).toBe(
      preview - (side === "left" ? delta : -delta),
    );
    fireEvent.pointerMove(handle, { ...pointer, clientX: 1000 });
    if (side === "left") fireEvent.pointerUp(handle, pointer);
    else fireEvent.pointerCancel(handle, pointer);
    expect(workspace.style.getPropertyValue(variable)).toBe(limit + "px");
  }
  cleanup();
  const restored = mount();
  expect(restored.style.getPropertyValue("--dock-left-user")).toBe("400px");
  expect(restored.style.getPropertyValue("--dock-right-user")).toBe("280px");
});

it("moves each divider with the arrows, jumps to its limits and resets independently", () => {
  const workspace = mount();
  for (const [side, min, max] of [
    ["left", 200, 400],
    ["right", 280, 576],
  ] as const) {
    const handle = divider(side);
    const press = (key: string, expected: number) => {
      fireEvent.keyDown(handle, { key });
      expect(handle.getAttribute("aria-valuenow")).toBe(String(expected));
    };
    press("Home", min);
    press(side === "left" ? "ArrowRight" : "ArrowLeft", min + 16);
    press(side === "left" ? "ArrowLeft" : "ArrowRight", min);
    press("End", max);
  }
  fireEvent.keyDown(divider("left"), { key: "Enter" });
  expect(workspace.style.getPropertyValue("--dock-left-user")).toBe("");
  expect(JSON.parse(localStorage.getItem(key)!)).toEqual({ right: 576 });
  fireEvent.doubleClick(divider("right"));
  expect(workspace.style.getPropertyValue("--dock-right-user")).toBe("");
  expect(localStorage.getItem(key)).toBeNull();
});

it("ignores invalid storage and hides the closed rail's divider", () => {
  localStorage.setItem(key, "{");
  mount(false);
  expect(
    screen.queryByRole("separator", { name: "Resize left panel" }),
  ).toBeNull();
  expect(divider("right").tabIndex).toBe(0);
});
