/// <reference types="node" />
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { ReactFlowProvider, type NodeProps } from "@xyflow/react";
import {
  applyWsEvent,
  initialState,
  previewSnapshot,
  setStudio,
  useStudioStore,
  visibleProjection,
} from "../../state/studioStore";
import { api } from "../../api/http";
import { UnitNode, type UnitFlowNode } from "../../canvas/UnitNode";
import { readdirSync, readFileSync } from "node:fs";
import { basename, join } from "node:path";
import { icons } from "../../canvas/icons";
import { layoutGraph } from "../../canvas/layoutEngine";
import { dmMembers, graphOf, type Unit } from "../../canvas/graph";
import { WorkspaceLayout } from "../../shell/WorkspaceLayout";
import type { ModelProjection, WsEvent } from "../../api/contracts";

const projection: ModelProjection = {
  rev: 3,
  state_seq: 2,
  dof: 0,
  mode: "simulate",
  struct_hash: "abc",
};
const base = {
  rev: 3,
  state_seq: 2,
  actor: "ui",
  timestamp: "2026-01-01T00:00:00Z",
};
afterEach(() => {
  cleanup();
  setStudio(initialState, true);
  vi.restoreAllMocks();
});
describe("sequenced workspace", () => {
  it("keeps opposing diagnostics, bounds iteration history, ignores replays and detects gaps", () => {
    let state = { ...initialState, projection } as typeof initialState;
    function send(event: WsEvent) {
      state = applyWsEvent(state, event);
    }
    send({ ...base, type: "topology_changed", seq: 1, struct_hash: "xyz" });
    expect(state.needsResync).toBe(true);
    state = { ...state, needsResync: false };
    send({
      ...base,
      type: "model_state_updated",
      seq: 2,
      dof: 1,
      actor: "mcp:agent",
      diff_summary: { unit_ids: ["M101"] },
    });
    expect(state.projection?.dof).toBe(1);
    expect(state.recentMcpEditUnitIds).toEqual(["M101"]);
    send({
      ...base,
      type: "solve_started",
      seq: 3,
      job_id: "j",
      mode: "simulate",
    });
    expect(state.staleWhileRunning).toBe(true);
    const row = { iter: 0, obj: 4, inf_pr: 0.1, inf_du: 0.2 };
    send({
      ...base,
      type: "solve_iteration",
      seq: 4,
      job_id: "j",
      iterations: [
        row,
        ...Array.from({ length: 2000 }, (_, i) => ({ ...row, iter: i + 1 })),
      ],
    });
    expect(state.iterations).toHaveLength(2000);
    expect(state.iterations[0].iter).toBe(1);
    const report = {
      dof: 0,
      unit_overlays: { M101: { uc: ["v"], oc: ["e"] } },
    };
    send({ ...base, type: "diagnostics_updated", seq: 5, report });
    expect(state.diagnostics).toEqual(report);
    send({
      ...base,
      type: "solve_finished",
      seq: 6,
      job_id: "j",
      status: "converged",
    });
    expect(state.activeJob).toBeNull();
    state = { ...state, needsResync: false };
    send({ ...base, type: "heartbeat", seq: 8 });
    expect(state.needsResync).toBe(true);
    send({ ...base, type: "model_state_updated", seq: 7, dof: -8 });
    expect(state.lastEventSeq).toBe(8);
    expect(state.projection?.dof).toBe(1);
  });
  it("keeps a detached preview through live edits and returns to the latest revision", () => {
    setStudio({ projection, rev: 3 });
    const point = { ...projection, rev: 1, dof: 6 };
    previewSnapshot(point);
    point.dof = 10;
    setStudio((s) =>
      applyWsEvent(s, {
        ...base,
        rev: 4,
        type: "model_state_updated",
        seq: 1,
        dof: 2,
      }),
    );
    expect(visibleProjection(useStudioStore.getState())?.dof).toBe(6);
    expect(useStudioStore.getState().rev).toBe(4);
    previewSnapshot(null);
    expect(visibleProjection(useStudioStore.getState())?.dof).toBe(2);
  });
});
it("renders all 36 theme-aware symbols, port directions and simultaneous EO badges", () => {
  const unit: Unit = {
    name: "M101",
    type_id: "Mixer",
    origin: "code",
    source: "hooks.py:14",
    client: "agent",
    ports: [
      { name: "inlet", side: "left", role: "inlet" },
      { name: "outlet", side: "right", role: "outlet" },
      { name: "vapor", side: "top", role: "outlet" },
      { name: "liquid", side: "bottom", role: "outlet" },
    ],
    overlay: { uc: ["v"], oc: ["e"], active_bounds: ["x"] },
  };
  const unitStyle = readFileSync("src/styles/studio.css", "utf8").match(
    /\.unit\s*\{([^}]+)\}/,
  )?.[1];
  expect(unitStyle).toBeDefined();
  expect(unitStyle).not.toMatch(/(?:border|background|box-shadow)\s*:/);
  expect(Object.keys(icons)).toHaveLength(36);
  expect(new Set(Object.values(icons)).size).toBe(36);
  const { container } = render(
    <ReactFlowProvider>
      {Object.keys(icons).map((icon) => (
        <UnitNode
          key={icon}
          {...({
            id: icon,
            data: { ...unit, icon },
          } as NodeProps<UnitFlowNode>)}
        />
      ))}
    </ReactFlowProvider>,
  );
  expect(container.querySelectorAll(".symbol svg[viewBox]")).toHaveLength(36);
  expect(
    container.querySelector(
      ".unit.card,.unit.box,.symbol marker,.symbol [style*=marker-]",
    ),
  ).toBeNull();
  expect(container.querySelectorAll(".port-arrow.target svg")).toHaveLength(36);
  expect(container.querySelectorAll(".port-arrow.source svg")).toHaveLength(
    108,
  );
  expect(
    new Set(
      Array.from(
        container.querySelectorAll(".symbol svg"),
        (svg) => svg.outerHTML,
      ),
    ),
  ).toHaveProperty("size", 34); // Exchangers 2–4 differ only in nozzle arrows.
  for (const side of ["left", "right", "top", "bottom"])
    expect(
      container.querySelectorAll(".react-flow__handle-" + side),
    ).toHaveLength(36);
  for (const badge of [
    "Custom Model",
    "AI Assistant",
    "Under · 1",
    "Over · 1",
    "Limits 1",
  ])
    expect(screen.getAllByText(badge)).toHaveLength(36);
  expect(screen.getAllByTitle("Custom equipment")).toHaveLength(36);
});
it("counts only local underconstrained variables and overconstrained equations", () => {
  const uc = ["fs.M.T", "fs.M.P", "fs.M.balance"];
  const oc = ["fs.M.F", "fs.M.flow", "fs.M.spec", "fs.M.limit"];
  const members = dmMembers({
    underconstrained: [
      { variables: [...uc.slice(0, 2), "fs.H.T"], equations: [uc[2]] },
    ],
    overconstrained: [
      { variables: [oc[0]], equations: [...oc.slice(1), "fs.H.spec"] },
    ],
  });
  const data: Unit = {
    name: "M",
    type_id: "Mixer",
    ports: [],
    members,
    overlay: { uc, oc, max_residual: 0.02 },
  };
  const { container } = render(
    <ReactFlowProvider>
      <UnitNode {...({ id: "M", data } as NodeProps<UnitFlowNode>)} />
    </ReactFlowProvider>,
  );
  expect(screen.getByText("Under · 2")).toBeTruthy();
  expect(screen.getByText("Over · 3")).toBeTruthy();
  expect(container.querySelector(".unit-residual-ring")).toBeNull();
  act(() => setStudio({ solveStatus: "failed" }));
  expect(container.querySelector(".unit-residual-ring.high")).toBeTruthy();
  expect(container.querySelector("article")!.style.color).toBe("");
});
it("uses a dedicated outlet color distinct from the overconstrained color in both themes", () => {
  const css = readFileSync("src/styles/studio.css", "utf8");
  expect(css).toMatch(
    /\.unit \.react-flow__handle\.source\s*\{\s*color: var\(--port-out\)/,
  );
  const colors = Array.from(
    css.matchAll(/--port-out: (#[0-9a-f]+);/g),
    (m) => m[1],
  );
  expect(colors).toHaveLength(2);
  for (const color of colors) expect(css).not.toContain("--oc: " + color);
});
function collectCss(dir: string): string[] {
  const files: string[] = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) files.push(...collectCss(full));
    else if (entry.name.endsWith(".css")) files.push(full);
  }
  return files;
}
it("keeps .unit selectors confined to studio.css and new CSS files monochrome without box-shadow", () => {
  const files = collectCss("src");
  expect(files.length).toBeGreaterThan(1);
  const newCss = new Set([
    "shell.css",
    "workspace.css",
    "pfd.css",
    "editor.css",
    "build.css",
  ]);
  const seenNew = new Set<string>();
  for (const file of files) {
    const name = basename(file);
    const css = readFileSync(file, "utf8");
    if (name !== "studio.css") {
      expect(css, `${file} must not contain .unit`).not.toMatch(
        /(?:^|[^a-zA-Z0-9_-])\.unit(?![a-zA-Z0-9_-])/,
      );
    }
    if (newCss.has(name)) {
      seenNew.add(name);
      expect(css, `${file} must not contain color literals`).not.toMatch(
        /#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?)\s*\(/i,
      );
      expect(css, `${file} must not contain box-shadow`).not.toMatch(
        /box-shadow/i,
      );
    }
  }
  expect(seenNew).toEqual(newCss);
});
it("routes a recycle orthogonally between fixed ports", async () => {
  const graph = graphOf({
    ...projection,
    topology: {
      units: { A: {}, B: {}, C: {} },
      arcs: ["AB", "BC", "CA"].map((name) => ({
        name,
        source: name[0] + ".outlet",
        destination: name[1] + ".inlet",
      })),
    },
  });
  const { positions, routes } = await layoutGraph(graph);
  expect(new Set(Object.values(positions).map((p) => p.x)).size).toBe(3);
  expect(Object.keys(routes)).toHaveLength(3);
  for (const route of Object.values(routes)) {
    expect(route.length).toBeGreaterThan(1);
    route
      .slice(1)
      .forEach((p, i) =>
        expect(p.x === route[i].x || p.y === route[i].y).toBe(true),
      );
  }
  expect(Object.values(routes).some((r) => r.at(-1)!.x < r[0].x)).toBe(true);
});
it("switches inspector tabs and mode and dispatches solve then cancel", async () => {
  setStudio({ projection, rev: 3 });
  const patch = vi.spyOn(api, "patch").mockResolvedValue({
    ok: true,
    rev: 4,
    state_seq: 2,
    struct_hash: "abc",
    dry_run: false,
  });
  vi.spyOn(api, "model").mockResolvedValue({
    ...projection,
    rev: 4,
    mode: "optimize",
  });
  const solve = vi
    .spyOn(api, "solve")
    .mockResolvedValue({ job_id: "test", status: "queued" });
  const cancel = vi
    .spyOn(api, "cancel")
    .mockResolvedValue({ job_id: "test", cancelled: true });
  render(
    <WorkspaceLayout panels={{ Diagnostics: () => <p>Report</p> }}>
      <main />
    </WorkspaceLayout>,
  );
  fireEvent.click(screen.getByText("Degrees of Freedom: 0 (Ready)"));
  expect(screen.getByText("Report")).toBeTruthy();
  fireEvent.click(screen.getAllByText("Optimization")[0]);
  await waitFor(() =>
    expect(
      screen.getAllByText("Optimization")[0].getAttribute("aria-pressed"),
    ).toBe("true"),
  );
  expect(patch).toHaveBeenCalledWith({
    expected_rev: 3,
    ops: [{ op: "set_mode", mode: "optimize" }],
  });
  fireEvent.click(screen.getByText("Run"));
  fireEvent.click(await screen.findByText("Stop"));
  expect(solve).toHaveBeenCalledWith({
    mode: "optimize",
    wait: false,
    pipeline: "auto",
  });
  expect(cancel).toHaveBeenCalledWith("test");
});
it("joins qualified stream names to keyed topology without changing the projection", () => {
  const model = {
    ...projection,
    topology: {
      units: { A: { ports: ["outlet"] }, B: { ports: ["inlet"] } },
      arcs: { pipe: { source: "fs.A.outlet", destination: "fs.B.inlet" } },
    },
    streams: [
      {
        name: "fs.pipe",
        source: "fs.A.outlet",
        destination: "fs.B.inlet",
        values: { temperature: 354, pressure: 200000 },
        units: { temperature: "K", pressure: "Pa" },
      },
    ],
  };
  const graph = graphOf(model);
  expect(graph.units[0].kpis).toEqual({ T: "354 K", P: "2.0 bar" });
  expect(graph.arcs[0].stream?.name).toBe("fs.pipe");
  expect(model.topology.arcs.pipe).not.toHaveProperty("stream");
});
