import { EnergyNode, type EnergyFlowNode } from "./EnergyNode";
import { EnergyEdge, type EnergyFlowEdge } from "./EnergyEdge";
import { StreamPopover } from "./StreamPopover";
import type { EnergyStreamInfo, FlowsheetOp } from "../api/contracts";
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
  SelectionMode,
  NodeChangeset,
  type Connection,
} from "@xyflow/react";
import { Network, Workflow } from "lucide-react";
import {
  type MultiSelection,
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
function clearSelection() {
  setStudio({
    multiSelection: null,
    selectedUnitId: null,
    selectedArcId: null,
    selectedEnergyId: null,
  });
}
function selectionOf(
  {
    multiSelection,
    selectedUnitId,
    selectedArcId,
    selectedEnergyId,
  } = useStudioStore.getState(),
): MultiSelection {
  return (
    multiSelection ?? {
      units: selectedUnitId ? [selectedUnitId] : [],
      arcs: selectedArcId ? [selectedArcId] : [],
      energy: selectedEnergyId ? [selectedEnergyId] : [],
    }
  );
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
  const state = useStudioStore();
  const {
    unitSystem,
    manifest,
    showEnergyStreams,
    canvasCommand,
    activeCenterTab,
    selectedUnitId,
    selectedEnergyId,
    selectedArcId: selectedArc,
    multiSelection,
  } = state;
  const selection = selectionOf(state);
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
    let timer: number;
    const observer = new ResizeObserver(() => {
      clearTimeout(timer);
      timer = window.setTimeout(() => {
        void fitView({
          padding: { left: 48, right: 172, y: 60 },
          maxZoom: 1.1,
        });
      }, 150);
    });
    observer.observe(canvas.current);
    return () => {
      clearTimeout(timer);
      observer.disconnect();
    };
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
        ? [{ ...n, selected: selection.energy.includes(n.data.id) }]
        : [];
    const u = graph.units.find((u) => u.name === n.id);
    return u
      ? [
          {
            ...n,
            selected: selection.units.includes(n.id),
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
  // Remember which arcs came only from the endpoints, so shrinking a
  // marquee never drops a stream the user explicitly added.
  const automatic = useRef(new WeakMap<MultiSelection, Set<string>>());
  function select(next: MultiSelection, derived: Set<string>) {
    automatic.current.set(next, derived);
    const { units, energy, arcs } = next;
    if (units.length + energy.length + arcs.length >= 2)
      setStudio({ multiSelection: next });
    else
      setStudio({
        multiSelection: null,
        selectedUnitId: units[0] ?? null,
        selectedEnergyId: energy[0] ?? null,
        selectedArcId: arcs[0] ?? null,
      });
  }
  function changeNodes(
    current: MultiSelection,
    changes: { id: string; selected: boolean }[],
  ) {
    const units = new Set(current.units),
      energy = new Set(current.energy);
    for (const { id, selected } of changes) {
      const duty = duties.find((d) => energyKey(d) === id);
      const ids = duty ? energy : units;
      const key = duty?.id ?? id;
      if (selected) ids.add(key);
      else ids.delete(key);
    }
    const arcs = new Set(
      current.arcs.filter((id) => !automatic.current.get(current)?.has(id)),
    );
    const derived = new Set<string>();
    for (const a of graph.arcs) {
      if (
        units.has(endpoint(a.source)[0]) &&
        units.has(endpoint(a.destination)[0]) &&
        !arcs.has(a.name)
      ) {
        arcs.add(a.name);
        derived.add(a.name);
      }
    }
    select(
      { units: [...units], energy: [...energy], arcs: [...arcs] },
      derived,
    );
  }
  useEffect(() => {
    function escape(event: KeyboardEvent) {
      if (
        event.defaultPrevented ||
        (event.target as Element | null)?.closest?.(
          "dialog, [role='dialog'], [role='menu'], input, select, textarea",
        )
      )
        return;
      if (event.key === "Escape" && activeCenterTab === "Flowsheet")
        clearSelection();
    }
    document.addEventListener("keydown", escape);
    return () => document.removeEventListener("keydown", escape);
  }, [activeCenterTab]);
  function deleteGroup(group: MultiSelection) {
    const removed = new Set(group.units);
    const arcs = new Set(group.arcs);
    for (const arc of graph.arcs)
      if (
        removed.has(endpoint(arc.source)[0]) ||
        removed.has(endpoint(arc.destination)[0])
      )
        arcs.add(arc.name);
    // Duties belong to equipment and have no independent remove operation.
    for (const duty of duties)
      if (removed.has(duty.unit)) removed.add(energyKey(duty));
    const ops: FlowsheetOp[] = [
      ...Array.from(arcs, (name) => ({ op: "remove_arc" as const, name })),
      ...group.units.map((name) => ({ op: "remove_unit" as const, name })),
    ];
    const [first, ...rest] = ops;
    if (!first) return;
    const positions = Object.fromEntries(
      Object.entries(positionsRef.current).filter(([id]) => !removed.has(id)),
    );
    const remaining = Object.fromEntries(
      Object.entries(manual.current).filter(([id]) => !arcs.has(id)),
    );
    void patch(first, ...rest, {
      op: "update_canvas_layout",
      layout: { ...positions, stream_routes: remaining },
    })
      .then(() => {
        manual.current = remaining;
        if (useStudioStore.getState().multiSelection === group)
          clearSelection();
      })
      .catch(showError);
  }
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
      else if (multiSelection) deleteGroup(multiSelection);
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
        selected: selection.arcs.includes(a.name),
        markerEnd: {
          type: MarkerType.ArrowClosed,
          color:
            selection.arcs.includes(a.name) || recycle
              ? "var(--accent)"
              : "var(--pipe)",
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
  const dragStart = useRef<Layout["positions"] | null>(null);
  function draggedNodes(primary: CanvasNode, group: CanvasNode[]) {
    return group.some((n) => n.id === primary.id) ? group : [primary, ...group];
  }
  function startDrag(moved: CanvasNode[]) {
    const starts = Object.fromEntries(
      moved.map((n) => [n.id, { ...n.position }]),
    );
    dragStart.current = starts;
    const affected = new Set(
      edges
        .filter((e) => starts[e.source] || starts[e.target])
        .map((e) => e.id),
    );
    setRoutes((r) =>
      Object.fromEntries(
        Object.entries(r).filter(
          ([id]) => !affected.has(id) || manual.current[id],
        ),
      ),
    );
  }
  function finishDrag(moved: CanvasNode[]) {
    const deltas = new Map(
      moved.map(({ id, position }) => {
        const start = dragStart.current?.[id] ?? positionsRef.current[id];
        positionsRef.current[id] = position;
        return [id, { x: position.x - start.x, y: position.y - start.y }];
      }),
    );
    dragStart.current = null;
    for (const { id, source, target } of edges) {
      const route = manual.current[id];
      if (!route) continue;
      const from = deltas.get(source),
        to = deltas.get(target);
      if (from && to) {
        manual.current[id] = route.map((p) => ({
          x: p.x + from.x,
          y: p.y + from.y,
        }));
        if (from.x !== to.x || from.y !== to.y) {
          const end = route.at(-1)!;
          manual.current[id] = anchorRoute(manual.current[id], false, {
            x: end.x + to.x,
            y: end.y + to.y,
          });
        }
      } else if (from || to) {
        const delta = (from ?? to)!;
        const point = from ? route[0] : route.at(-1)!;
        manual.current[id] = anchorRoute(route, !!from, {
          x: point.x + delta.x,
          y: point.y + delta.y,
        });
      }
    }
    setRoutes((r) => ({ ...r, ...manual.current }));
    persist(positionsRef.current, manual.current);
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
        selectionOnDrag
        panOnDrag={[1, 2]}
        selectionMode={SelectionMode.Full}
        selectionKeyCode={null}
        multiSelectionKeyCode={["Shift", "Meta", "Control"]}
        onSelectionStart={clearSelection}
        onNodesChange={(changes) => {
          const selected = changes.getByType("select");
          if (selected.length) changeNodes(selectionOf(), selected);
          const other = changes.toArray().filter((c) => c.type !== "select");
          if (other.length) onNodesChange(new NodeChangeset(other));
        }}
        onNodeDragStart={(_, n, dragged) => startDrag(draggedNodes(n, dragged))}
        onNodeDragStop={(_, n, dragged) => finishDrag(draggedNodes(n, dragged))}
        // XYDrag also calls the node callbacks first for a bounding-box drag.
        onSelectionDragStart={(_, dragged) => {
          if (!dragStart.current) startDrag(dragged);
        }}
        onSelectionDragStop={(_, dragged) => {
          if (dragStart.current) finishDrag(dragged);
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
        onNodeClick={(event, n) => {
          // React Flow emits select changes before click in the same event.
          // Toggle from the selection rendered before that event.
          if (event.shiftKey || event.metaKey || event.ctrlKey) {
            changeNodes(selection, [{ id: n.id, selected: !n.selected }]);
          } else if (n.type === "energy")
            setStudio({
              selectedEnergyId: n.data.id,
              activeRightTab: "Calculation Parameters",
            });
          else setStudio({ selectedUnitId: n.id });
        }}
        onEdgeClick={(event, e) => {
          if (event.shiftKey || event.metaKey || event.ctrlKey) {
            if (e.type === "energy") {
              const duty = duties.find((d) => energyKey(d) === e.id);
              if (duty)
                changeNodes(selection, [
                  { id: e.id, selected: !selection.energy.includes(duty.id) },
                ]);
            } else {
              const derived = new Set(automatic.current.get(selection));
              derived.delete(e.id);
              const arcs = selection.arcs.includes(e.id)
                ? selection.arcs.filter((id) => id !== e.id)
                : [...selection.arcs, e.id];
              select({ ...selection, arcs }, derived);
            }
          } else if (e.type === "energy")
            setStudio({
              selectedEnergyId:
                duties.find((d) => energyKey(d) === e.id)?.id ?? null,
              activeRightTab: "Calculation Parameters",
            });
          else {
            setStudio({
              selectedArcId: e.id,
              activeRightTab: "Inlet / Outlet Streams",
            });
          }
        }}
        onPaneClick={clearSelection}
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
