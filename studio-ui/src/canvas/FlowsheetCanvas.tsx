import { EnergyNode, type EnergyFlowNode } from "./EnergyNode";
import { EnergyEdge, type EnergyFlowEdge } from "./EnergyEdge";
import { StreamPopover } from "./StreamPopover";
import type { EnergyStreamInfo } from "../api/contracts";
import "./pfd.css";
import {
  formatStreamName,
  formatUnitName,
  nextStreamName,
} from "../utils/engineeringFormat";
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
  energyKey,
  energyName,
  dmMembers,
  endpoint,
  graphOf,
  height,
  width,
  type Graph,
} from "./graph";
import { layoutGraph, type Layout } from "./layoutEngine";
type CanvasNode = UnitFlowNode | EnergyFlowNode;
const nodeTypes = { unit: UnitNode, energy: EnergyNode },
  edgeTypes = { stream: StreamEdge, energy: EnergyEdge };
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
  const {
    unitSystem,
    manifest,
    showEnergyStreams,
    canvasCommand,
    activeCenterTab,
    selectedUnitId,
    selectedEnergyId,
  } = useStudioStore();
  const graph = useMemo(() => graphOf(model, unitSystem), [model, unitSystem]);
  const duties =
    manifest?.units
      ?.flatMap((u) => u.energy ?? [])
      .filter((e) => graph.units.some((u) => u.name === e.unit)) ?? [];
  const [popover, open] = useState<{ x: number; y: number } | null>(null);
  function inspect(x: number, y: number) {
    const box = canvas.current!.getBoundingClientRect();
    open({
      x: Math.max(0, Math.min(box.width - 304, x - box.left)),
      y: Math.max(0, Math.min(box.height - 330, y - box.top)),
    });
  }
  const [nodes, setNodes, onNodesChange] = useNodesState<CanvasNode>([]);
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
    duties,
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
    const shape: Graph & { duties: EnergyStreamInfo[] } = JSON.parse(structure);
    if (!shape.units.length) {
      setNodes([]);
      setBusy(false);
      return;
    }
    // The service publishes canvas edits directly and the planner nests initial positions.
    const saved = (model?.topology?.canvas ??
      model?.topology?.canvas_layout) as
      | { positions?: Layout["positions"]; stream_routes?: Layout["routes"] }
      | undefined;
    if (!generation && saved && !preview) {
      const positions = saved as Layout["positions"];
      for (const key of [
        ...shape.units.map((u) => u.name),
        ...shape.duties.map(energyKey),
      ]) {
        const point = positions[key] ?? saved.positions?.[key];
        if (Number.isFinite(point?.x) && Number.isFinite(point?.y))
          positionsRef.current[key] ??= point;
      }
      for (const arc of shape.arcs) {
        const route = saved.stream_routes?.[arc.name];
        if (
          Array.isArray(route) &&
          route.length >= 2 &&
          route.every((p) => Number.isFinite(p?.x) && Number.isFinite(p?.y))
        )
          manual.current[arc.name] ??= route;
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
        const energyNodes: EnergyFlowNode[] = shape.duties.map((e, i) => {
          const id = energyKey(e),
            parent = placed[e.unit];
          const offset = shape.duties
            .slice(0, i)
            .filter((d) => d.unit === e.unit && d.kind === e.kind).length;
          const position = custom[id] ?? {
            x: parent.x,
            y:
              parent.y +
              (e.kind === "work" ? -58 - offset * 30 : 84 + offset * 30),
          };
          placed[id] = position;
          return {
            id,
            type: "energy",
            ariaLabel: energyName(e) + " · " + formatUnitName(e.unit),
            data: { ...e },
            position,
            width: 140,
            height: e.kind === "work" ? 22 : 90,
            className: e.kind === "heat" ? "heat-duty" : undefined,
            connectable: false,
          };
        });
        if (!preview) {
          positionsRef.current = placed;
          if (resetPending.current) {
            resetPending.current = false;
            persist(placed, {});
          }
        }
        setNodes([
          ...energyNodes,
          ...shape.units.map((u): UnitFlowNode => ({
            id: u.name,
            ariaLabel: formatUnitName(u.name, u.type_id),
            type: "unit",
            data: u,
            position: placed[u.name],
            width,
            height,
          })),
        ]);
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
  const units = nodes.flatMap<CanvasNode>((n) => {
    if (n.type === "energy")
      return showEnergyStreams
        ? [{ ...n, selected: n.data.id === selectedEnergyId }]
        : [];
    const u = graph.units.find((u) => u.name === n.id);
    return u
      ? [
          {
            ...n,
            data: {
              ...u,
              power: duties.some((e) => e.unit === u.name),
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
                  ? (client ?? "AI Assistant")
                  : undefined,
              converged: !preview && solved,
            },
          },
        ]
      : [];
  });
  const selectedArc = useStudioStore((s) => s.selectedArcId);
  useEffect(() => {
    if (activeCenterTab !== "Flowsheet" || !canvas.current?.clientWidth) return;
    const id = requestAnimationFrame(
      () =>
        void fitView({
          padding: { left: 48, right: 172, y: 60 },
          maxZoom: 1.1,
        }),
    );
    return () => cancelAnimationFrame(id);
  }, [activeCenterTab, showEnergyStreams, fitView]);
  function arrange() {
    manual.current = {};
    positionsRef.current = {};
    relayout((g) => g + 1);
    resetPending.current = true;
  }
  useEffect(() => {
    if (!canvasCommand) return;
    setStudio({ canvasCommand: null });
    if (canvasCommand.kind === "fit")
      void fitView({ padding: { left: 48, right: 172, y: 60 }, maxZoom: 1.1 });
    else if (!locked && !busy) {
      if (canvasCommand.kind === "layout") arrange();
      else if (selectedArc) replaceStream(selectedArc);
      else if (selectedUnitId)
        void patch({ op: "remove_unit", name: selectedUnitId })
          .then(() => setStudio({ selectedUnitId: null }))
          .catch(showError);
    }
  }, [canvasCommand]);
  useEffect(() => open(null), [selectedArc, selectedEnergyId, activeCenterTab]);
  const edges: (StreamFlowEdge | EnergyFlowEdge)[] =
    graph.arcs.map<StreamFlowEdge>((a) => {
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
          inspect,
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
  if (showEnergyStreams)
    for (const e of duties) {
      const value = model?.variables?.find((v) => v.name === e.variable)?.value;
      edges.push({
        type: "energy",
        id: energyKey(e),
        source: energyKey(e),
        target: e.unit,
        sourceHandle: "power",
        targetHandle: "power",
        reconnectable: false,
        selectable: false,
        data: { reverse: e.kind === "heat" && (value ?? 0) < 0 },
      });
    }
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
          {
            op: "update_canvas_layout",
            layout: {
              ...positionsRef.current,
              [name]: { x, y },
              stream_routes: manual.current,
            },
          },
        ).catch((error) => {
          delete dropped.current[name];
          showError(error);
        });
      }}
    >
      <ReactFlow<CanvasNode, StreamFlowEdge | EnergyFlowEdge>
        proOptions={{ hideAttribution: true }}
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
        onNodeDoubleClick={(event, n) => {
          if (n.type === "energy") {
            event.stopPropagation();
            inspect(event.clientX, event.clientY);
          }
        }}
        onNodeClick={(_, n) =>
          n.type === "energy"
            ? setStudio({
                selectedEnergyId: n.data.id,
                activeRightTab: "Calculation Parameters",
              })
            : setStudio({ selectedUnitId: n.id, selectedArcId: null })
        }
        onEdgeClick={(_, e) =>
          e.type === "energy"
            ? setStudio({
                selectedEnergyId:
                  duties.find((d) => energyKey(d) === e.id)?.id ?? null,
                activeRightTab: "Calculation Parameters",
              })
            : setStudio({
                selectedArcId: e.id,
                selectedUnitId: null,
                activeRightTab: "Inlet / Outlet Streams",
              })
        }
        onPaneClick={() =>
          setStudio({
            selectedUnitId: null,
            selectedArcId: null,
            selectedEnergyId: null,
          })
        }
        connectionLineComponent={ConnectionPreview}
        connectionRadius={24}
        edgesReconnectable={!locked}
        reconnectRadius={24}
        onConnect={(c) => {
          if (!locked && c.sourceHandle && c.targetHandle)
            void patch(addStream(c, nextStreamName(graph.arcs))).catch(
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
          <button disabled={busy || !units.length || locked} onClick={arrange}>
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
      {popover && <StreamPopover {...popover} close={() => open(null)} />}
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
