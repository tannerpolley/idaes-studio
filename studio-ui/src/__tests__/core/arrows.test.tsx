import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import type { ReactFlowProps, EdgeProps } from "@xyflow/react";
import { FlowsheetCanvas } from "../../canvas/FlowsheetCanvas";
import { StreamEdge, type StreamFlowEdge } from "../../canvas/StreamEdge";
import type { UnitFlowNode } from "../../canvas/UnitNode";
import { initialState, setStudio } from "../../state/studioStore";
import { api } from "../../api/http";

let flow: ReactFlowProps<UnitFlowNode, StreamFlowEdge>;
vi.mock("@xyflow/react", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@xyflow/react")>()),
  ReactFlow: (props: typeof flow) => {
    flow = props;
    return null;
  },
  useReactFlow: () => ({ screenToFlowPosition: (p: unknown) => p }),
  BaseEdge: ({ path }: { path?: string }) => (
    <path className="react-flow__edge-path" d={path} />
  ),
  EdgeLabelRenderer: () => null,
}));
afterEach(() => {
  cleanup();
  setStudio(initialState, true);
  vi.restoreAllMocks();
});
it("creates a stream and atomically moves its destination, preserving its name", async () => {
  const projection = {
    rev: 1,
    state_seq: 1,
    struct_hash: "abc",
    dof: 0,
    topology: {
      units: { A: {}, B: {}, C: {} },
      arcs: [{ name: "S1", source: "A.out", destination: "B.in" }],
    },
  };
  setStudio({ projection, rev: 1 });
  const patch = vi
    .spyOn(api, "patch")
    .mockResolvedValue({
      ok: true,
      struct_hash: "abc",
      rev: 1,
      state_seq: 1,
      dry_run: false,
    });
  vi.spyOn(api, "model").mockResolvedValue(projection);
  render(<FlowsheetCanvas />);
  const conn = {
    source: "A",
    sourceHandle: "out",
    target: "C",
    targetHandle: "in",
  };
  flow.onConnect!(conn);
  const add = {
    op: "add_arc",
    name: "S2",
    source: "A.out",
    destination: "C.in",
  };
  expect(patch).toHaveBeenCalledWith({ expected_rev: 1, ops: [add] });
  flow.onReconnect!(flow.edges![0], conn);
  expect(patch).toHaveBeenLastCalledWith({
    expected_rev: 1,
    ops: [
      { op: "remove_arc", name: "S1" },
      { ...add, name: "S1" },
    ],
  });
  await waitFor(() => expect(api.model).toHaveBeenCalledTimes(2));
});
it("passes both arc diagnostics to the same stream and highlights its route", () => {
  const overlay = { uc: ["fs.S1.flow"], oc: ["fs.S1.balance"] };
  setStudio({
    projection: {
      rev: 1,
      state_seq: 1,
      struct_hash: "abc",
      dof: 0,
      topology: {
        units: { A: {}, B: {} },
        arcs: [{ name: "S1", source: "A.out", destination: "B.in" }],
      },
    },
    diagnostics: { dof: 0, arc_overlays: { "fs.S1": overlay } },
  });
  render(<FlowsheetCanvas />);
  const data = flow.edges![0].data;
  expect(data?.overlay).toEqual(overlay);
  const props = {
    id: "S1",
    data: {
      ...data,
      route: [
        { x: 0, y: 10 },
        { x: 160, y: 10 },
      ],
    },
  } as EdgeProps<StreamFlowEdge>;
  const { container } = render(
    <svg>
      <StreamEdge {...props} />
    </svg>,
  );
  for (const kind of ["uc", "oc"])
    expect(
      container.querySelector(".stream-highlight." + kind)?.getAttribute("d"),
    ).toBe("M0,10 L160,10");
});
it("drags a straight pipe into an orthogonal bypass and saves on release", () => {
  const move = vi.fn();
  const props = {
    id: "S1",
    selected: true,
    sourceX: 0,
    sourceY: 10,
    targetX: 160,
    targetY: 10,
    data: {
      route: [
        { x: 0, y: 10 },
        { x: 160, y: 10 },
      ],
      move,
    },
  } as unknown as EdgeProps<StreamFlowEdge>;
  const { container } = render(
    <svg>
      <StreamEdge {...props} />
    </svg>,
  );
  const grip = container.querySelector(".bend")!;
  const group = grip.parentElement!;
  group.setPointerCapture = vi.fn();
  fireEvent.pointerDown(grip, { pointerId: 1, clientX: 80, clientY: 10 });
  fireEvent.pointerMove(group, { pointerId: 1, clientX: 90, clientY: 50 });
  const route = [
    { x: 0, y: 10 },
    { x: 24, y: 10 },
    { x: 24, y: 50 },
    { x: 136, y: 50 },
    { x: 136, y: 10 },
    { x: 160, y: 10 },
  ];
  expect(move).not.toHaveBeenCalled();
  expect(
    container.querySelector(".react-flow__edge-path")?.getAttribute("d"),
  ).toBe("M0,10 L24,10 L24,50 L136,50 L136,10 L160,10");
  fireEvent.pointerUp(group, { pointerId: 1, clientX: 90, clientY: 50 });
  expect(move).toHaveBeenLastCalledWith(route, true);
});
