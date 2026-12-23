import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import type { ReactFlowProps } from "@xyflow/react";
import { FlowsheetCanvas } from "../../canvas/FlowsheetCanvas";
import { labelScale } from "../../canvas/LabelScale";
import * as build from "../../state/build";
import * as examples from "../../state/examples";
import { requestCanvas } from "../../state/commands";
import { api } from "../../api/http";
import {
  initialState,
  setStudio,
  useStudioStore,
} from "../../state/studioStore";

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
vi.mock("../../canvas/layoutEngine", () => ({
  layoutGraph: async (g: { units: { name: string }[] }) => ({
    positions: Object.fromEntries(
      g.units.map((u, i) => [u.name, { x: i * 200, y: 0 }]),
    ),
    routes: {},
  }),
}));
const base = { rev: 1, state_seq: 1, dof: 0, struct_hash: "x" };
const model = {
  ...base,
  topology: {
    units: {
      Feed1: { type_id: "x:Feed", ports: ["outlet"] },
      Heater1: { type_id: "x:Heater", ports: ["inlet", "outlet"] },
    },
    arcs: { S1: { source: "Feed1.outlet", destination: "Heater1.inlet" } },
  },
  variables: [
    {
      name: "fs.Feed1.properties[0.0].temperature",
      value: 300,
      fixed: false,
      units: "K",
    },
  ],
};
const summary = {
  category: "c",
  description: "d",
  ecosystem: "IDAES" as const,
};
const state = useStudioStore.getState;
const mouse = {
  clientX: 5,
  clientY: 5,
  stopPropagation() {},
} as unknown as React.MouseEvent;

beforeEach(() => {
  fitView.mockClear();
  vi.spyOn(api, "examples").mockResolvedValue({
    examples: ["a", "b", "c", "d"].map((id) => ({
      ...summary,
      id,
      title: "Example " + id,
      solved: id === "d",
    })),
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  setStudio(initialState, true);
});

it("offers three examples, solved first, and loads the chosen one", async () => {
  const load = vi.spyOn(examples, "loadExample").mockResolvedValue(undefined);
  setStudio({ projection: { ...base, topology: { units: {} } }, rev: 1 });
  render(<FlowsheetCanvas />);
  await screen.findByText("Example d");
  expect(screen.getAllByRole("listitem").map((li) => li.textContent)).toEqual([
    expect.stringContaining("Example d"),
    expect.stringContaining("Example a"),
    expect.stringContaining("Example b"),
  ]);
  fireEvent.click(screen.getByText("Example d"));
  expect(load).toHaveBeenCalledExactlyOnceWith("d");
  await waitFor(() => expect(screen.queryByText("Opening…")).toBeNull());
  fireEvent.click(screen.getByRole("button", { name: "Browse all examples" }));
  expect(state().activeCenterTab).toBe("Examples");
  fireEvent.click(
    screen.getByRole("button", { name: "Set up compounds & thermodynamics" }),
  );
  expect(state().activeCenterTab).toBe("Compounds & Thermodynamics");
});
it("opens the palette, or focuses its search when it is already open", async () => {
  setStudio({ projection: { ...base, topology: { units: [] } }, rev: 1 });
  render(
    <>
      <FlowsheetCanvas />
      <input data-palette-search aria-label="Search catalog" />
    </>,
  );
  const add = screen.getByRole("button", { name: "Add equipment" });
  fireEvent.click(add);
  expect(state()).toMatchObject({ leftRailOpen: true, leftRailTab: "Palette" });
  const search = screen.getByLabelText("Search catalog");
  await waitFor(() => expect(document.activeElement).toBe(search));
  act(() => search.blur());
  fireEvent.click(add);
  expect(document.activeElement).toBe(search);
  expect(state().leftRailOpen).toBe(true);
});
it("shows no start surface over equipment", () => {
  setStudio({ projection: model, rev: 1 });
  render(<FlowsheetCanvas />);
  expect(screen.queryByLabelText("Start a flowsheet")).toBeNull();
});
it("deletes a single unit through the full delete batch", async () => {
  const remove = vi.spyOn(build, "deleteItems").mockResolvedValue(undefined);
  setStudio({ projection: model, rev: 1 });
  render(<FlowsheetCanvas />);
  await waitFor(() => expect(flow.nodes).toHaveLength(2));
  act(() => setStudio({ selectedUnitId: "Feed1" }));
  act(() => requestCanvas("delete"));
  expect(remove).toHaveBeenCalledExactlyOnceWith(
    { units: ["Feed1"], arcs: [] },
    expect.objectContaining({
      positions: expect.objectContaining({ Heater1: { x: 200, y: 0 } }),
    }),
  );
  await act(async () => {});
});
it("floors the automatic fit but not the explicit command", async () => {
  setStudio({ projection: model, rev: 1 });
  render(<FlowsheetCanvas />);
  await waitFor(() => expect(fitView).toHaveBeenCalled());
  expect(fitView.mock.lastCall![0]).toMatchObject({
    padding: { top: "16px", x: "24px", bottom: "38px" },
    minZoom: 0.45,
  });
  fitView.mockClear();
  act(() => requestCanvas("fit"));
  expect(fitView.mock.calls[0][0]).not.toHaveProperty("minZoom");
});
it("explains a rejected drop, stays quiet on a cancelled one, and marks open ports", async () => {
  setStudio({ projection: model, rev: 1 });
  render(<FlowsheetCanvas />);
  await waitFor(() => expect(flow.nodes).toHaveLength(2));
  const from = { nodeId: "Heater1", id: "outlet", type: "source" };
  const end = (toHandle: unknown) =>
    act(() =>
      flow.onConnectEnd!(new MouseEvent("mouseup"), {
        fromHandle: from,
        toHandle,
        isValid: false,
      } as never),
    );
  act(() =>
    flow.onConnectStart!(new MouseEvent("mousedown"), {
      nodeId: "Heater1",
      handleId: "outlet",
      handleType: "source",
    }),
  );
  const targets = (id: string) =>
    flow.nodes!.find((n) => n.id === id)!.data.targets;
  expect(targets("Heater1")).toEqual(["outlet"]);
  expect(targets("Feed1")).toEqual([]);
  end(from);
  expect(state().error).toBeNull();
  expect(targets("Feed1")).toBeUndefined();
  end({ nodeId: "Heater1", id: "inlet", type: "target" });
  expect(state().error).toBe("A stream cannot connect Heater 1 to itself");
});
it("opens the stream editor from the line and specifies a calculated feed value", async () => {
  const patch = vi
    .spyOn(api, "patch")
    .mockResolvedValue({ ...base, ok: true, dry_run: true, dof_after: 0 });
  vi.spyOn(api, "model").mockResolvedValue(model);
  setStudio({ projection: model, rev: 1, unitSystem: "SI" });
  render(<FlowsheetCanvas />);
  await waitFor(() => expect(flow.nodes).toHaveLength(2));
  // The first click of the gesture selects the stream and must not close it.
  act(() => flow.onEdgeClick!(mouse, flow.edges![0]));
  act(() => flow.onEdgeDoubleClick!(mouse, flow.edges![0]));
  screen.getByRole("dialog", { name: "Stream conditions" });
  expect(screen.queryByRole("spinbutton")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Specify Temperature" }));
  fireEvent.change(screen.getByLabelText("Temperature"), {
    target: { value: "350" },
  });
  await waitFor(() =>
    expect(patch).toHaveBeenCalledWith({
      expected_rev: 1,
      dry_run: true,
      ops: [
        {
          op: "set_spec",
          target: model.variables[0].name,
          value: 350,
          fixed: true,
        },
      ],
    }),
  );
  act(() => flow.onPaneClick!(mouse));
  expect(screen.queryByRole("dialog")).toBeNull();
});
it("keeps 13 px unit names at 11 px or more on screen down to the automatic floor", () => {
  for (const zoom of [0.45, 0.57, 0.8, 1])
    expect(13 * labelScale(zoom) * zoom).toBeGreaterThanOrEqual(11);
  expect(labelScale(0.1)).toBe(2.2);
});
