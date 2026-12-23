import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, render, waitFor } from "@testing-library/react";
import type { ReactFlowProps, NodeProps, EdgeProps } from "@xyflow/react";
import { FlowsheetCanvas } from "../../canvas/FlowsheetCanvas";
import { EnergyEdge, type EnergyFlowEdge } from "../../canvas/EnergyEdge";
import { EnergyNode, type EnergyFlowNode } from "../../canvas/EnergyNode";
import { setStudio, initialState } from "../../state/studioStore";
import { api } from "../../api/http";

let flow: ReactFlowProps;
const fitView = vi.fn();
vi.mock("@xyflow/react", async (original) => ({
  ...(await original<typeof import("@xyflow/react")>()),
  useReactFlow: () => ({ fitView }),
  ReactFlow: (props: ReactFlowProps) => {
    flow = props;
    return (
      <>
        {props.nodes?.map((n) =>
          n.type === "energy" ? (
            <EnergyNode
              key={n.id}
              {...(n as unknown as NodeProps<EnergyFlowNode>)}
            />
          ) : (
            <article key={n.id} />
          ),
        )}
        <svg>
          {props.edges?.map((e) =>
            e.type === "energy" ? (
              <EnergyEdge
                key={e.id}
                {...({
                  ...e,
                  sourceX: 10,
                  sourceY: 80,
                  targetX: 20,
                  targetY: 10,
                } as EdgeProps<EnergyFlowEdge>)}
              />
            ) : (
              <path
                key={e.id}
                markerEnd={e.markerEnd ? "url(#material)" : undefined}
              />
            ),
          )}
        </svg>
      </>
    );
  },
}));
vi.mock("../../canvas/layoutEngine", () => ({
  layoutGraph: async () => ({
    positions: { H: { x: 10, y: 20 }, C: { x: 300, y: 20 } },
    routes: {},
  }),
}));
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  setStudio(initialState, true);
});
it("keeps energy separate from material arrows and persists all positions after dragging", async () => {
  const units = [
    { name: "H", type_id: "Heater" },
    { name: "C", type_id: "Compressor" },
  ];
  const energy = units.map(({ name }, i) => ({
    id: name + ".duty",
    kind: i ? ("work" as const) : ("heat" as const),
    unit: name,
    variable: "fs." + name + ".duty",
    target: name + ".duty",
  }));
  const projection = {
    rev: 1,
    state_seq: 1,
    dof: 0,
    struct_hash: "x",
    topology: {
      canvas: { H: { x: 10, y: 20 }, energy__C__duty: { x: 333, y: 111 } },
      units,
      arcs: [{ name: "a01", source: "H.out", destination: "C.in" }],
    },
    variables: energy.map((e, i) => ({
      name: e.variable,
      fixed: true,
      value: i ? 3054.32 : -1e-12,
      units: "W",
    })),
  };
  setStudio({
    rev: 1,
    projection,
    manifest: {
      rev: 1,
      struct_hash: "x",
      units: units.map((u, i) => ({ ...u, energy: [energy[i]] })),
    },
  });
  const patch = vi
    .spyOn(api, "patch")
    .mockResolvedValue({ ...projection, dry_run: false, ok: true });
  vi.spyOn(api, "model").mockResolvedValue(projection);
  const { container } = render(<FlowsheetCanvas />);
  await waitFor(() =>
    expect(container.querySelectorAll(".energy-stream")).toHaveLength(2),
  );
  expect(container.querySelectorAll(".energy-edge")).toHaveLength(2);
  expect(
    container.querySelectorAll('.energy-edge path[stroke-dasharray="2 3"]'),
  ).toHaveLength(2);
  expect(container.querySelectorAll("path[marker-end]")).toHaveLength(1);
  expect(container.textContent).toContain("Q 0 kW");
  expect(container.textContent).toContain("W 3.054 kW");
  expect(
    container
      .querySelectorAll(".energy-edge path[transform]")[0]
      .getAttribute("transform"),
  ).toContain("translate(10 80)");
  const node = flow.nodes!.find((n) => n.id === "energy__H__duty")!;
  expect(node.position.y).toBe(104);
  flow.onNodeDragStop!(
    new MouseEvent("mouseup"),
    { ...node, position: { x: 33, y: 42 } },
    [],
  );
  expect(patch).toHaveBeenCalledWith({
    expected_rev: 1,
    ops: [
      {
        op: "update_canvas_layout",
        layout: {
          H: { x: 10, y: 20 },
          C: { x: 300, y: 20 },
          energy__H__duty: { x: 33, y: 42 },
          energy__C__duty: { x: 333, y: 111 },
          stream_routes: {},
        },
      },
    ],
  });
});

it("shows no duty until a solve has calculated one, then marks it out of date after an edit", async () => {
  const variable = "fs.H.duty";
  const model = {
    rev: 1,
    state_seq: 1,
    dof: 0,
    struct_hash: "x",
    topology: { units: [{ name: "H", type_id: "Heater" }], arcs: [] },
    variables: [{ name: variable, fixed: false, value: 0, units: "W" }],
  };
  setStudio({
    rev: 1,
    projection: model,
    manifest: {
      rev: 1,
      struct_hash: "x",
      units: [
        {
          name: "H",
          type_id: "Heater",
          energy: [
            { id: "H.duty", kind: "heat", unit: "H", variable, target: "H.duty" },
          ],
        },
      ],
    },
  });
  const { container } = render(<FlowsheetCanvas />);
  await waitFor(() =>
    expect(container.querySelector(".energy-stream")).toBeTruthy(),
  );
  const canvas = container.querySelector(".canvas")!;
  expect(container.querySelector(".energy-stream")!.textContent).toBe("Q —");
  act(() => setStudio({ solveStatus: "converged", resultsRev: 1 }));
  expect(container.querySelector(".energy-stream")!.textContent).toBe("Q 0 kW");
  expect(canvas.hasAttribute("data-stale")).toBe(false);
  act(() => setStudio({ solveStatus: null, rev: 2 }));
  expect(container.querySelector(".energy-stream")!.textContent).toBe("Q 0 kW");
  expect(canvas.hasAttribute("data-stale")).toBe(true);
});
