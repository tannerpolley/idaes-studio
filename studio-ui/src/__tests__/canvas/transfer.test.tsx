import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  waitFor,
} from "@testing-library/react";
import type { EdgeProps, ReactFlowProps } from "@xyflow/react";
import { FlowsheetCanvas } from "../../canvas/FlowsheetCanvas";
import { graphOf, transfersOf } from "../../canvas/graph";
import { StreamEdge, type StreamFlowEdge } from "../../canvas/StreamEdge";
import { TransferEdge, type TransferFlowEdge } from "../../canvas/TransferEdge";
import { api } from "../../api/http";
import { requestCanvas } from "../../state/commands";
import {
  initialState,
  previewSnapshot,
  setStudio,
  useStudioStore,
} from "../../state/studioStore";

let flow: ReactFlowProps;
vi.mock("@xyflow/react", async (original) => ({
  ...(await original<typeof import("@xyflow/react")>()),
  useReactFlow: () => ({
    fitView: vi.fn(),
    screenToFlowPosition: (p: unknown) => p,
  }),
  EdgeLabelRenderer: ({ children }: { children: React.ReactNode }) => (
    <foreignObject>{children}</foreignObject>
  ),
  ReactFlow: (props: ReactFlowProps) => {
    flow = props;
    return null;
  },
}));
vi.mock("../../canvas/layoutEngine", () => ({
  layoutGraph: async (g: { units: { name: string }[] }) => ({
    positions: Object.fromEntries(
      g.units.map((u, i) => [u.name, { x: i * 300, y: 0 }]),
    ),
    routes: {},
  }),
}));

const transfer = {
  source: "Hot.liq_outlet",
  destination: "Cold.inlet",
  note: "Set in model code.",
};
const model = {
  rev: 1,
  state_seq: 1,
  dof: 0,
  struct_hash: "x",
  topology: {
    units: {
      Feed1: { type_id: "x:Feed", ports: ["outlet"] },
      Hot: { type_id: "x:Flash", ports: ["inlet", "liq_outlet"] },
      Cold: { type_id: "x:Heater", ports: ["inlet", "outlet"] },
    },
    arcs: { S1: { source: "Feed1.outlet", destination: "Hot.inlet" } },
    canvas: { transfers: [transfer] },
  },
  variables: [{ name: "fs.Hot.duty", value: 1, fixed: false, units: "W" }],
};
const energy = ["Hot", "Cold"].map((unit) => ({
  id: unit + ".duty",
  kind: "heat" as const,
  unit,
  variable: "fs." + unit + ".duty",
  target: unit + ".duty",
}));
const manifest = {
  rev: 1,
  struct_hash: "x",
  units: energy.map((e) => ({ name: e.unit, type_id: "x", energy: [e] })),
};
const name = "transfer__Hot.liq_outlet__Cold.inlet";
const state = useStudioStore.getState;
const mouse = {
  clientX: 5,
  clientY: 5,
  stopPropagation() {},
} as unknown as React.MouseEvent;
const drawn = () =>
  flow.edges!.find((e) => e.type === "transfer") as
    TransferFlowEdge | undefined;
async function open() {
  setStudio({ projection: model, manifest, rev: 1 });
  render(<FlowsheetCanvas />);
  await waitFor(() => expect(flow.nodes).toHaveLength(5));
}

beforeEach(() => {
  vi.spyOn(api, "examples").mockResolvedValue({ examples: [] });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  setStudio(initialState, true);
});

it("reads declared transfers and skips anything malformed", () => {
  const graph = graphOf(model);
  const read = (transfers: unknown) => transfersOf({ transfers }, graph);
  const { note: _, ...bare } = transfer;
  expect(read([transfer])).toEqual([{ name, ...transfer }]);
  expect(
    read([{ ...transfer, source: "fs.Hot.liq_outlet" }, transfer]),
  ).toHaveLength(1);
  for (const note of [undefined, 3, "  "])
    expect(read([{ ...bare, note }])).toEqual([{ name, ...bare }]);
  for (const canvas of [undefined, null, 7, "x", [], {}])
    expect(transfersOf(canvas, graph)).toEqual([]);
  for (const list of [null, {}, "x", 3, [null, 1, "x", [], {}]])
    expect(read(list)).toEqual([]);
  for (const wrong of [
    { source: 4 },
    { source: "Hot" },
    { source: "Hot.nowhere" },
    { destination: "Gone.inlet" },
    { destination: null },
    { source: transfer.destination, destination: transfer.source },
  ])
    expect(read([{ ...transfer, ...wrong }])).toEqual([]);
});

it("draws a transfer that is no stream and cannot be edited", async () => {
  const patch = vi.spyOn(api, "patch");
  await open();
  expect(flow.edges!.filter((e) => e.type === "stream")).toHaveLength(1);
  expect(drawn()).toMatchObject({
    id: name,
    selectable: false,
    focusable: false,
    reconnectable: false,
    deletable: false,
    data: { title: "Hot → Cold\nSet in model code.\nRead-only" },
  });
  expect(drawn()!.markerEnd).toBeUndefined();
  const hot = flow.nodes!.find((n) => n.id === "Hot")!.data;
  expect(hot).toMatchObject({
    connected: ["inlet"],
    transferred: ["liq_outlet"],
  });
  act(() => flow.onEdgeClick!(mouse, drawn()!));
  act(() =>
    flow.onEdgeClick!(
      { ...mouse, shiftKey: true } as React.MouseEvent,
      drawn()!,
    ),
  );
  act(() => flow.onEdgeDoubleClick!(mouse, drawn()!));
  expect(state()).toMatchObject({ selectedArcId: null, multiSelection: null });
  expect(document.querySelector(".stream-popover")).toBeNull();
  act(() => requestCanvas("delete"));
  expect(patch).not.toHaveBeenCalled();
});

it("saves layouts without touching the declaration", async () => {
  const patch = vi
    .spyOn(api, "patch")
    .mockResolvedValue({ ...model, dry_run: false, ok: true });
  vi.spyOn(api, "model").mockResolvedValue(model);
  await open();
  const node = flow.nodes!.find((n) => n.id === "Cold")!;
  await act(async () =>
    flow.onNodeDragStop!(
      new MouseEvent("mouseup"),
      { ...node, position: { x: 700, y: 90 } },
      [],
    ),
  );
  expect(patch).toHaveBeenCalledOnce();
  expect(JSON.stringify(patch.mock.calls)).not.toContain("transfer");
});

it("keeps the transfer through a trade-off preview without canvas data", async () => {
  await open();
  const { canvas: _, ...topology } = model.topology;
  await act(async () => previewSnapshot({ ...model, topology }));
  await waitFor(() => expect(flow.nodes).toHaveLength(5));
  expect(drawn()?.id).toBe(name);
});

it("never reroutes for new results", async () => {
  await open();
  await waitFor(() => expect(drawn()?.data?.route).toBeTruthy());
  const before = flow.edges!.map((e) => e.data?.route);
  const nodes = flow.nodes;
  act(() =>
    setStudio({
      projection: {
        ...structuredClone(model),
        state_seq: 2,
        variables: [{ ...model.variables[0], value: 9e9 }],
      },
      solveStatus: "converged",
    }),
  );
  expect(flow.nodes).not.toBe(nodes);
  flow.edges!.forEach((e, i) => expect(e.data?.route).toBe(before[i]));
});

it("drops a new heat duty below a bottom port's stream", async () => {
  await open();
  const y = (unit: string) =>
    flow.nodes!.find((n) => n.id === `energy__${unit}__duty`)!.position.y;
  expect(y("Hot")).toBe(134);
  expect(y("Cold")).toBe(84);
});

it("draws a hollow line and its own arrowhead, not a stream marker", () => {
  const props = {
    id: name,
    data: {
      title: "Hot → Cold",
      route: [
        { x: 0, y: 0 },
        { x: 0, y: 40 },
        { x: 90, y: 40 },
      ],
    },
  } as EdgeProps<TransferFlowEdge>;
  const { container } = render(
    <svg>
      <TransferEdge {...props} />
    </svg>,
  );
  expect(container.querySelector("[marker-end]")).toBeNull();
  for (const line of [".wall", ".bore"])
    expect(container.querySelector(line)!.getAttribute("d")).toBe(
      "M0,0 L0,40 L80,40",
    );
  expect(container.querySelector(".head")!.getAttribute("transform")).toBe(
    "translate(90 40) rotate(0)",
  );
  const badge = container.querySelector(".transfer-label")!;
  expect(badge.textContent).toBe("Package transfer");
  expect(badge.getAttribute("title")).toBe("Hot → Cold");
});

it("holds a dragged segment locally and restores the route on cancel", () => {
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
  const path = () =>
    container.querySelector(".react-flow__edge-path")!.getAttribute("d");
  const group = container.querySelector(".grips")!;
  group.setPointerCapture = vi.fn();
  const drag = () => {
    fireEvent.pointerDown(container.querySelector(".bend")!, {
      pointerId: 1,
      clientX: 80,
      clientY: 10,
    });
    fireEvent.pointerMove(group, { pointerId: 1, clientX: 90, clientY: 50 });
  };
  const start = path();
  drag();
  expect(path()).toBe("M0,10 L24,10 L24,50 L136,50 L136,10 L160,10");
  expect(move).not.toHaveBeenCalled();
  fireEvent.pointerCancel(group, { pointerId: 1 });
  expect(path()).toBe(start);
  expect(move).not.toHaveBeenCalled();
  drag();
  fireEvent.pointerUp(group, { pointerId: 1, clientX: 90, clientY: 50 });
  expect(move).toHaveBeenCalledOnce();
  expect(move.mock.lastCall![0]).toHaveLength(6);
});
