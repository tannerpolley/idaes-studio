import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import {
  NodeChangeset,
  EdgeChangeset,
  SelectionMode,
  type ReactFlowProps,
} from "@xyflow/react";
import type { MouseEvent as ReactMouseEvent } from "react";
import { FlowsheetCanvas } from "../../canvas/FlowsheetCanvas";
import { RightInspector } from "../../shell/RightInspector";
import {
  initialState,
  setStudio,
  useStudioStore,
} from "../../state/studioStore";
import { api } from "../../api/http";

let flow: ReactFlowProps;
const fitView = vi.fn();
vi.mock("@xyflow/react", async (original) => ({
  ...(await original<typeof import("@xyflow/react")>()),
  useReactFlow: () => ({ fitView }),
  ReactFlow: (props: ReactFlowProps) => {
    flow = props;
    return null;
  },
}));
const positions = {
  P1: { x: 0, y: 0 },
  P2: { x: 200, y: 100 },
  P3: { x: 400, y: 200 },
};
const routes = {
  a01: [
    { x: 10, y: 0 },
    { x: 80, y: 0 },
    { x: 80, y: 100 },
    { x: 200, y: 100 },
  ],
  a02: [
    { x: 210, y: 100 },
    { x: 300, y: 100 },
    { x: 300, y: 200 },
    { x: 400, y: 200 },
  ],
};
vi.mock("../../canvas/layoutEngine", () => ({
  layoutGraph: async () => ({ positions, routes: {} }),
}));
const projection = {
  rev: 1,
  state_seq: 1,
  dof: 0,
  struct_hash: "x",
  topology: {
    units: Object.keys(positions).map((name) => ({ name, type_id: "Pump" })),
    arcs: [
      { name: "a01", source: "fs.P1.out", destination: "fs.P2.in" },
      { name: "a02", source: "fs.P2.out", destination: "fs.P3.in" },
    ],
    canvas: { ...positions, stream_routes: routes },
  },
};
const state = useStudioStore.getState;
const node = (id: string) => flow.nodes!.find((n) => n.id === id)!;
const edge = (id: string) => flow.edges!.find((e) => e.id === id)!;
const click = (modifiers: Partial<ReactMouseEvent>) =>
  modifiers as ReactMouseEvent;
function marquee() {
  act(() => {
    flow.onNodesChange!(
      new NodeChangeset(
        ["P1", "P2"].map((id) => ({ id, type: "select", selected: true })),
      ),
    );
    flow.onEdgesChange?.(
      new EdgeChangeset(
        ["a01", "a02"].map((id) => ({ id, type: "select", selected: true })),
      ),
    );
  });
}
let resize: () => void;
beforeEach(async () => {
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(callback: () => void) {
        resize = callback;
      }
      observe() {}
      disconnect() {}
    },
  );
  setStudio(
    {
      ...initialState,
      projection,
      rev: 1,
      manifest: {
        rev: 1,
        struct_hash: "x",
        units: [
          {
            name: "P1",
            type_id: "Pump",
            energy: [
              {
                id: "P1.duty",
                unit: "P1",
                kind: "work",
                variable: "fs.P1.duty",
                target: "P1.duty",
              },
            ],
          },
        ],
      },
    },
    true,
  );
  vi.spyOn(api, "patch").mockResolvedValue({
    ...projection,
    ok: true,
    dry_run: false,
  });
  vi.spyOn(api, "model").mockResolvedValue(projection);
  vi.spyOn(api, "status").mockResolvedValue({
    rev: 1,
    state_seq: 1,
    undo_depth: 0,
    redo_depth: 0,
  });
  render(
    <>
      <FlowsheetCanvas />
      <RightInspector panels={{}} />
    </>,
  );
  await waitFor(() => expect(flow.nodes).toHaveLength(4));
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  setStudio(initialState, true);
});
it("selects enclosed units and their shared stream, with inspector drill-down and clear", () => {
  expect(flow).toMatchObject({
    selectionOnDrag: true,
    selectionMode: SelectionMode.Full,
    panOnDrag: [1, 2],
    selectionKeyCode: null,
    multiSelectionKeyCode: ["Shift", "Meta", "Control"],
  });
  marquee();
  expect(state().multiSelection).toEqual({
    units: ["P1", "P2"],
    arcs: ["a01"],
    energy: [],
  });
  expect(node("P1").selected).toBe(true);
  expect(edge("a01").selected).toBe(true);
  expect(edge("a02").selected).toBe(false);
  screen.getByText("3 items selected");
  fireEvent.click(screen.getByRole("button", { name: "Stream 1" }));
  expect(state()).toMatchObject({ selectedArcId: "a01", multiSelection: null });
  act(() => flow.onPaneClick!(click({})));
  marquee();
  fireEvent.click(screen.getByRole("button", { name: "Clear Selection" }));
  expect(state()).toMatchObject({
    selectedArcId: null,
    selectedUnitId: null,
    selectedEnergyId: null,
    multiSelection: null,
  });
});
it("toggles equipment, duties and explicit streams through React Flow's select-then-click sequence", () => {
  act(() => flow.onNodeClick!(click({}), node("P1")));
  const toggle = (id: string) =>
    act(() => {
      const n = node(id);
      flow.onNodesChange!(
        new NodeChangeset([{ id, type: "select", selected: !n.selected }]),
      );
      flow.onNodeClick!(click({ shiftKey: true }), n);
    });
  toggle("P2");
  expect(state().multiSelection?.arcs).toEqual(["a01"]);
  toggle("P2");
  expect(state().selectedUnitId).toBe("P1");
  const stream = () =>
    act(() => flow.onEdgeClick!(click({ metaKey: true }), edge("a02")));
  stream();
  toggle("energy__P1__duty");
  expect(state().multiSelection).toEqual({
    units: ["P1"],
    arcs: ["a02"],
    energy: ["P1.duty"],
  });
  stream();
  expect(state().multiSelection?.arcs).toEqual([]);
  fireEvent.click(screen.getByRole("button", { name: "Pump 1 · Shaft Work" }));
  expect(state().selectedEnergyId).toBe("P1.duty");
  const { container } = render(
    <>
      <dialog open>
        <button>Close</button>
      </dialog>
      <div role="menu">
        <button>Dismiss</button>
      </div>
      <input />
      <button onKeyDown={(event) => event.preventDefault()}>Cancel</button>
    </>,
  );
  for (const target of container.querySelectorAll("button, input")) {
    fireEvent.keyDown(target, { key: "Escape" });
    expect(state().selectedEnergyId).toBe("P1.duty");
  }
  fireEvent.keyDown(document, { key: "Escape" });
  expect(state().selectedEnergyId).toBeNull();
});
it.each(["node", "box"])(
  "moves shared bends once and anchors the boundary stream on a %s drag",
  async (kind) => {
    marquee();
    const start = [node("P1"), node("P2")];
    const stop = start.map((n) => ({
      ...n,
      position: { x: n.position.x + 15, y: n.position.y - 10 },
    }));
    const event = new MouseEvent("mousemove");
    await act(async () => {
      flow.onNodeDragStart!(event, start[0], start);
      if (kind === "box") flow.onSelectionDragStart!(click({}), start);
      flow.onNodeDragStop!(event, stop[0], stop);
      if (kind === "box") flow.onSelectionDragStop!(click({}), stop);
    });
    expect(api.patch).toHaveBeenCalledTimes(1);
    expect(vi.mocked(api.patch).mock.calls[0][0].ops).toEqual([
      {
        op: "update_canvas_layout",
        layout: expect.objectContaining({
          P1: { x: 15, y: -10 },
          P2: { x: 215, y: 90 },
          P3: positions.P3,
          stream_routes: {
            a01: [
              { x: 25, y: -10 },
              { x: 95, y: -10 },
              { x: 95, y: 90 },
              { x: 215, y: 90 },
            ],
            a02: [{ x: 225, y: 90 }, { x: 300, y: 90 }, ...routes.a02.slice(2)],
          },
        }),
      },
    ]);
  },
);
it("deletes attached streams once before equipment and drops their routes atomically", async () => {
  marquee();
  fireEvent.click(screen.getByRole("button", { name: "Delete Selection" }));
  await waitFor(() => expect(state().multiSelection).toBeNull());
  expect(api.patch).toHaveBeenCalledTimes(1);
  expect(vi.mocked(api.patch).mock.calls[0][0].ops).toEqual([
    { op: "remove_arc", name: "a01" },
    { op: "remove_arc", name: "a02" },
    { op: "remove_unit", name: "P1" },
    { op: "remove_unit", name: "P2" },
    {
      op: "update_canvas_layout",
      layout: { P3: positions.P3, stream_routes: {} },
    },
  ]);
});

it("refits once after the last resize and cancels pending work on unmount", () => {
  vi.useFakeTimers();
  fitView.mockClear();
  resize();
  vi.advanceTimersByTime(100);
  resize();
  vi.advanceTimersByTime(149);
  expect(fitView).not.toHaveBeenCalled();
  vi.advanceTimersByTime(1);
  expect(fitView).toHaveBeenCalledTimes(1);
  resize();
  cleanup();
  vi.advanceTimersByTime(150);
  expect(fitView).toHaveBeenCalledTimes(1);
});
