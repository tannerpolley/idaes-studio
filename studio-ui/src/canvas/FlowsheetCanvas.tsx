import { useEffect, useMemo, useState, useRef } from "react";
import {
  Background,
  Controls,
  MiniMap,
  Panel,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  useNodesState,
  MarkerType,
} from "@xyflow/react";
import { Network, Workflow } from "lucide-react";
import {
  patch,
  previewSnapshot,
  setStudio,
  showError,
  useStudioStore,
  visibleProjection,
} from "../state/studioStore";
import { UnitNode, type UnitFlowNode } from "./UnitNode";
import { StreamEdge, type StreamFlowEdge } from "./StreamEdge";
import { endpoint, graphOf, height, width, type Graph } from "./graph";
import { layoutGraph, type Layout } from "./layoutEngine";
const nodeTypes = { unit: UnitNode },
  edgeTypes = { stream: StreamEdge };
export const paletteMime = "application/idaes-unit";
function nextName(base: string, items: { name: string }[]) {
  let n = 1;
  while (items.some((item) => item.name === base + n)) n++;
  return base + n;
}
function Canvas() {
  const model = useStudioStore(visibleProjection);
  const preview = useStudioStore((s) => !!s.paretoPreviewSnapshot);
  const locked =
    useStudioStore((s) => !!s.activeJob || s.staleWhileRunning) || preview;
  const report = useStudioStore((s) =>
    preview ? model?.diagnostics : s.diagnostics,
  );
  const client = useStudioStore((s) => s.mcpClient),
    edits = useStudioStore((s) => s.recentMcpEditUnitIds);
  const solved = useStudioStore((s) => s.solveStatus === "converged");
  const graph = useMemo(() => graphOf(model), [model]);
  const [nodes, setNodes, onNodesChange] = useNodesState<UnitFlowNode>([]);
  const [routes, setRoutes] = useState<Layout["routes"]>({});
  const [generation, relayout] = useState(0);
  const { fitView, screenToFlowPosition } = useReactFlow();
  const [busy, setBusy] = useState(false);
  const dropped = useRef<Layout["positions"]>({});
  const canvas = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!canvas.current || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      void fitView({ padding: 42, maxZoom: 1.1 });
    });
    observer.observe(canvas.current);
    return () => observer.disconnect();
  }, [fitView]);
  // Keep manual positions through numerical updates and solve iterations.
  const structure = JSON.stringify({
    units: graph.units.map(({ name, ports }) => ({ name, ports })),
    arcs: graph.arcs.map(({ name, source, destination }) => ({
      name,
      source,
      destination,
    })),
  });
  useEffect(() => {
    const controller = new AbortController();
    const shape: Graph = JSON.parse(structure);
    if (!shape.units.length) {
      setNodes([]);
      setBusy(false);
      return;
    }
    setBusy(true);
    layoutGraph(shape, controller.signal)
      .then(({ positions, routes }) => {
        if (controller.signal.aborted) return;
        setNodes(
          shape.units.map((u) => ({
            id: u.name,
            type: "unit",
            data: u,
            position: dropped.current[u.name] ?? positions[u.name],
            width,
            height,
          })),
        );
        setRoutes(Object.keys(dropped.current).length ? {} : routes);
        dropped.current = {};
        requestAnimationFrame(() => {
          if (!controller.signal.aborted)
            void fitView({ padding: 42, maxZoom: 1.1 });
        });
      })
      .catch((error) => {
        if (!controller.signal.aborted) showError(error);
      })
      .finally(() => {
        if (!controller.signal.aborted) setBusy(false);
      });
    return () => controller.abort();
  }, [structure, generation, fitView, setNodes]);
  const units = nodes.flatMap((n) => {
    const u = graph.units.find((u) => u.name === n.id);
    return u
      ? [
          {
            ...n,
            data: {
              ...u,
              overlay:
                report?.unit_overlays?.[u.name] ??
                report?.unit_overlays?.["fs." + u.name],
              client:
                !preview && edits.includes(u.name)
                  ? (client ?? undefined)
                  : undefined,
              converged: !preview && solved,
            },
          },
        ]
      : [];
  });
  const selectedArc = useStudioStore((s) => s.selectedArcId);
  const edges: StreamFlowEdge[] = graph.arcs.map((a) => {
    const [source, sourceHandle] = endpoint(a.source),
      [target, targetHandle] = endpoint(a.destination);
    const route = routes[a.name];
    return {
      id: a.name,
      type: "stream",
      source,
      target,
      sourceHandle: sourceHandle || null,
      targetHandle: targetHandle || null,
      selected: selectedArc === a.name,
      markerEnd: { type: MarkerType.ArrowClosed, color: "var(--pipe)" },
      data: {
        ...a,
        route,
        recycle: a.recycle ?? (!!route && route.at(-1)!.x < route[0].x),
      },
    };
  });
  return (
    <main
      ref={canvas}
      className="canvas"
      onDragOver={(e) => {
        if (!locked) e.preventDefault();
      }}
      onDrop={(e) => {
        e.preventDefault();
        if (locked) return;
        const type_id =
          e.dataTransfer.getData(paletteMime) ||
          e.dataTransfer.getData("text/plain");
        if (!type_id) return;
        const name = nextName(
          type_id.split(":").pop()!.replace(/\W/g, "_"),
          graph.units,
        );
        const { x, y } = screenToFlowPosition({ x: e.clientX, y: e.clientY });
        dropped.current[name] = { x, y };
        void patch(
          { op: "add_unit", name, type_id },
          { op: "update_canvas_layout", layout: { [name]: { x, y } } },
        ).catch((error) => {
          delete dropped.current[name];
          showError(error);
        });
      }}
    >
      <ReactFlow<UnitFlowNode, StreamFlowEdge>
        nodes={units}
        edges={edges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        onNodesChange={onNodesChange}
        onNodeDragStart={() => setRoutes({})}
        nodesConnectable={!locked}
        nodesDraggable={!locked}
        deleteKeyCode={null}
        onNodeClick={(_, n) =>
          setStudio({ selectedUnitId: n.id, selectedArcId: null })
        }
        onEdgeClick={(_, e) =>
          setStudio({
            selectedArcId: e.id,
            selectedUnitId: null,
            activeRightTab: "Streams",
          })
        }
        onPaneClick={() =>
          setStudio({ selectedUnitId: null, selectedArcId: null })
        }
        onConnect={(c) => {
          if (!locked && c.sourceHandle && c.targetHandle)
            void patch({
              op: "add_arc",
              name: nextName("S", graph.arcs),
              source: c.source + "." + c.sourceHandle,
              destination: c.target + "." + c.targetHandle,
            }).catch(showError);
        }}
        minZoom={0.08}
        maxZoom={2}
      >
        <Background gap={20} size={1.15} color="var(--grid)" />
        <Controls showInteractive={false} />
        <MiniMap
          pannable
          zoomable
          nodeColor="var(--pipe)"
          maskColor="var(--mask)"
          style={{ width: 132, height: 84 }}
        />
        <Panel position="top-left">
          <button
            disabled={busy || !units.length}
            onClick={() => relayout((g) => g + 1)}
          >
            <Network />
            {busy ? "Routing…" : "Auto-Layout"}
          </button>
        </Panel>
        {preview && (
          <Panel position="top-center">
            <button className="preview" onClick={() => previewSnapshot(null)}>
              Viewing immutable Pareto snapshot — Exit Preview
            </button>
          </Panel>
        )}
      </ReactFlow>
      {!graph.units.length && (
        <div className="empty">
          <Workflow size={34} />
          <strong>{model ? "Empty flowsheet" : "Waiting for model"}</strong>
          {model && (
            <button
              onClick={() =>
                setStudio({ leftRailOpen: true, leftRailTab: "Palette" })
              }
            >
              Open Palette
            </button>
          )}
        </div>
      )}
    </main>
  );
}
export function FlowsheetCanvas() {
  return (
    <ReactFlowProvider>
      <Canvas />
    </ReactFlowProvider>
  );
}
