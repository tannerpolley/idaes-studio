import { formatStreamName, formatUnitName } from "../utils/engineeringFormat";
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
  type Connection,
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
import {
  anchorRoute,
  ConnectionPreview,
  StreamEdge,
  type StreamFlowEdge,
} from "./StreamEdge";
import {
  dmMembers,
  endpoint,
  graphOf,
  height,
  width,
  type Graph,
} from "./graph";
import { layoutGraph, type Layout } from "./layoutEngine";
const nodeTypes = { unit: UnitNode },
  edgeTypes = { stream: StreamEdge };
export const paletteMime = "application/idaes-unit";
function nextName(base: string, items: { name: string }[]) {
  let n = 1;
  while (items.some((item) => item.name === base + n)) n++;
  return base + n;
}
function addStream(c: Connection, name: string) {
  return {
    op: "add_arc" as const,
    name,
    source: c.source + "." + c.sourceHandle,
    destination: c.target + "." + c.targetHandle,
  };
}
function Canvas() {
  const model = useStudioStore(visibleProjection);
  const preview = useStudioStore((s) => !!s.paretoPreviewSnapshot);
  const locked =
    useStudioStore((s) => !!s.activeJob || s.staleWhileRunning) || preview;
  const report = useStudioStore((s) =>
    preview ? model?.diagnostics : s.diagnostics,
  );
  const members = useMemo(() => dmMembers(report?.dm), [report?.dm]);
  const client = useStudioStore((s) => s.mcpClient),
    edits = useStudioStore((s) => s.recentMcpEditUnitIds);
  const solved = useStudioStore((s) => s.solveStatus === "converged");
  const graph = useMemo(() => graphOf(model), [model]);
  const [nodes, setNodes, onNodesChange] = useNodesState<UnitFlowNode>([]);
  const [routes, setRoutes] = useState<Layout["routes"]>({});
  const reconnecting = useRef<string | null>(null);
  const manual = useRef<Layout["routes"]>({});
  const positionsRef = useRef<Layout["positions"]>({});
  const persist = (
    positions: Layout["positions"],
    routes: Layout["routes"],
  ) => {
    void patch({
      op: "update_canvas_layout",
      layout: { ...positions, stream_routes: routes },
    }).catch(showError);
  };
  function replaceStream(name: string, connection?: Connection) {
    const previous = manual.current[name];
    delete manual.current[name];
    const ops = connection ? [addStream(connection, name)] : [];
    const layout = previous
      ? [
          {
            op: "update_canvas_layout" as const,
            layout: {
              ...positionsRef.current,
              stream_routes: { ...manual.current },
            },
          },
        ]
      : [];
    void patch({ op: "remove_arc", name }, ...ops, ...layout)
      .then(() => {
        if (!connection && useStudioStore.getState().selectedArcId === name)
          setStudio({ selectedArcId: null });
      })
      .catch((error) => {
        if (previous) manual.current[name] = previous;
        showError(error);
      });
  }
  const resetPending = useRef(false);
  const [generation, relayout] = useState(0);
  const { fitView, screenToFlowPosition } = useReactFlow();
  const [busy, setBusy] = useState(false);
  const dropped = useRef<Layout["positions"]>({});
  const canvas = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!canvas.current || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      void fitView({ padding: { left: 48, right: 172, y: 60 }, maxZoom: 1.1 });
    });
    observer.observe(canvas.current);
    return () => observer.disconnect();
  }, [fitView]);
  // Keep manual positions through numerical updates and solve iterations.
  const structure = JSON.stringify({
    units: graph.units.map(({ name, ports, type_id }) => ({
      name,
      ports,
      type_id,
    })),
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
    const saved = model?.topology?.canvas_layout as
      (Layout["positions"] & { stream_routes?: Layout["routes"] }) | undefined;
    if (
      !generation &&
      saved &&
      !preview &&
      !Object.keys(positionsRef.current).length
    ) {
      for (const u of shape.units)
        if (saved[u.name]) positionsRef.current[u.name] ??= saved[u.name];
      for (const arc of shape.arcs) {
        const route = saved.stream_routes?.[arc.name];
        if (
          Array.isArray(route) &&
          route.length >= 2 &&
          route.every((p) => Number.isFinite(p?.x) && Number.isFinite(p?.y))
        )
          manual.current[arc.name] = route;
      }
    }
    setBusy(true);
    layoutGraph(shape, controller.signal)
      .then(({ positions, routes }) => {
        if (controller.signal.aborted) return;
        const custom = preview
          ? {}
          : { ...positionsRef.current, ...dropped.current };
        const placed = Object.fromEntries(
          shape.units.map((u) => [u.name, custom[u.name] ?? positions[u.name]]),
        );
        if (!preview) {
          positionsRef.current = placed;
          if (resetPending.current) {
            resetPending.current = false;
            persist(placed, {});
          }
        }
        setNodes(
          shape.units.map((u) => ({
            id: u.name,
            ariaLabel: formatUnitName(u.name, u.type_id),
            type: "unit",
            data: u,
            position: placed[u.name],
            width,
            height,
          })),
        );
        const moved = shape.units.some(
          ({ name }) =>
            placed[name].x !== positions[name].x ||
            placed[name].y !== positions[name].y,
        );
        setRoutes({
          ...(!moved ? routes : {}),
          ...(!preview ? manual.current : {}),
        });
        dropped.current = {};
        requestAnimationFrame(() => {
          if (!controller.signal.aborted)
            void fitView({
              padding: { left: 48, right: 172, y: 60 },
              maxZoom: 1.1,
            });
        });
      })
      .catch((error) => {
        if (!controller.signal.aborted) showError(error);
      })
      .finally(() => {
        if (!controller.signal.aborted) setBusy(false);
      });
    return () => controller.abort();
  }, [structure, generation, fitView, setNodes, preview]);
  const units = nodes.flatMap((n) => {
    const u = graph.units.find((u) => u.name === n.id);
    return u
      ? [
          {
            ...n,
            data: {
              ...u,
              connected: graph.arcs
                .flatMap((a) => [a.source, a.destination])
                .map(endpoint)
                .filter(([name]) => name === u.name)
                .map(([, port]) => port),
              members,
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
    const recycle =
      a.recycle ??
      (route?.length
        ? route.at(-1)!.x < route[0].x
        : positionsRef.current[target]?.x < positionsRef.current[source]?.x);
    return {
      id: a.name,
      ariaLabel: formatStreamName(a.name),
      type: "stream",
      source,
      target,
      sourceHandle: sourceHandle || null,
      targetHandle: targetHandle || null,
      selected: selectedArc === a.name,
      markerEnd: {
        type: MarkerType.ArrowClosed,
        color:
          selectedArc === a.name || recycle ? "var(--accent)" : "var(--pipe)",
        markerUnits: "userSpaceOnUse",
        width: 32,
        height: 32,
      },
      data: {
        ...a,
        overlay:
          report?.arc_overlays?.[a.name] ??
          report?.arc_overlays?.["fs." + a.name],
        route,
        recycle,
        move: locked
          ? undefined
          : (points, save) => {
              setRoutes((r) => ({ ...r, [a.name]: points }));
              if (save) {
                manual.current[a.name] = points;
                persist(positionsRef.current, manual.current);
              }
            },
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
        onNodeDragStart={(_, n, dragged) => {
          const affected = new Set([n.id, ...dragged.map((d) => d.id)]);
          const ids = edges
            .filter((e) => affected.has(e.source) || affected.has(e.target))
            .map((e) => e.id);

          setRoutes((r) =>
            Object.fromEntries(
              Object.entries(r).filter(
                ([id]) => !ids.includes(id) || manual.current[id],
              ),
            ),
          );
        }}
        onNodeDragStop={(_, n, dragged) => {
          for (const edge of edges) {
            const route = manual.current[edge.id];
            if (!route) continue;
            for (const d of dragged.length ? dragged : [n]) {
              if (d.id !== edge.source && d.id !== edge.target) continue;
              const old = positionsRef.current[d.id];
              const end = d.id === edge.source ? 0 : route.length - 1;
              const prev = route[end];
              const delta = {
                x: d.position.x - old.x,
                y: d.position.y - old.y,
              };
              manual.current[edge.id] = anchorRoute(
                manual.current[edge.id],
                end === 0,
                { x: prev.x + delta.x, y: prev.y + delta.y },
              );
            }
          }
          setRoutes((r) => ({ ...r, ...manual.current }));
          for (const d of [n, ...dragged])
            positionsRef.current[d.id] = d.position;
          persist(positionsRef.current, manual.current);
        }}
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
            activeRightTab: "Inlet / Outlet Streams",
          })
        }
        onPaneClick={() =>
          setStudio({ selectedUnitId: null, selectedArcId: null })
        }
        connectionLineComponent={ConnectionPreview}
        connectionRadius={24}
        edgesReconnectable={!locked}
        reconnectRadius={24}
        onConnect={(c) => {
          if (!locked && c.sourceHandle && c.targetHandle)
            void patch(addStream(c, nextName("S", graph.arcs))).catch(
              showError,
            );
        }}
        onReconnectStart={(_, edge) => {
          reconnecting.current = edge.id;
        }}
        onReconnect={(edge, c) => {
          reconnecting.current = null;
          if (locked || !c.sourceHandle || !c.targetHandle) return;
          if (
            edge.source === c.source &&
            edge.target === c.target &&
            edge.sourceHandle === c.sourceHandle &&
            edge.targetHandle === c.targetHandle
          )
            return;
          replaceStream(edge.id, c);
        }}
        onReconnectEnd={(event, edge, _, state) => {
          const pending = reconnecting.current === edge.id;
          reconnecting.current = null;
          if (
            !locked &&
            pending &&
            !state.toNode &&
            !state.isValid &&
            event.target instanceof Element &&
            event.target.classList.contains("react-flow__pane")
          ) {
            replaceStream(edge.id);
          }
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
            disabled={busy || !units.length || locked}
            onClick={() => {
              manual.current = {};
              positionsRef.current = {};
              relayout((g) => g + 1);
              resetPending.current = true;
            }}
          >
            <Network />
            {busy ? "Routing…" : "Auto-Layout"}
          </button>
        </Panel>
        {preview && (
          <Panel position="top-center">
            <button className="preview" onClick={() => previewSnapshot(null)}>
              Viewing a read-only trade-off snapshot — Exit Preview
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
