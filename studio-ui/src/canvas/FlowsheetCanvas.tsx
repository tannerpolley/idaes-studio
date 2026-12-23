import { EnergyNode, type EnergyFlowNode } from "./EnergyNode";
import { EnergyEdge, type EnergyFlowEdge } from "./EnergyEdge";
import { StreamPopover } from "./StreamPopover";
import { StartSurface } from "./StartSurface";
import { LabelScale } from "./LabelScale";
import { connectionProblem } from "./connection";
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
  SelectionMode,
  NodeChangeset,
  type Connection,
  type FitViewOptions,
  type OnConnectEnd,
} from "@xyflow/react";
import { Network } from "lucide-react";
import { addCatalogItem, deleteItems } from "../state/build";
import {
  type MultiSelection,
  isEmptyFlowsheet,
  isLocked,
  isStale,
  isUnverified,
  patch,
  previewSnapshot,
  setStudio,
  showError,
  useStudioStore,
  visibleProjection,
} from "../state/studioStore";
import { UnitNode, type UnitFlowNode } from "./UnitNode";
import {
  ConnectionPreview,
  StreamEdge,
  streamLabel,
  type StreamFlowEdge,
} from "./StreamEdge";
import { TransferEdge, type TransferFlowEdge } from "./TransferEdge";
import {
  anchorRoute,
  dutyBox,
  dutyLine,
  placeLabel,
  placeLabels,
  routeAll,
  unitBoxes,
  type LabelPlace,
} from "./routing";
import {
  energyKey,
  energyName,
  dmMembers,
  endpoint,
  graphOf,
  transfersOf,
  height,
  width,
  type Graph,
  type Transfer,
  type Unit,
} from "./graph";
import { layoutGraph, type Layout } from "./layoutEngine";
type CanvasNode = UnitFlowNode | EnergyFlowNode;
const nodeTypes = { unit: UnitNode, energy: EnergyNode },
  edgeTypes = {
    stream: StreamEdge,
    energy: EnergyEdge,
    transfer: TransferEdge,
  };
export const paletteMime = "application/idaes-unit";
// The view fits the nodes. Values below the lowest equipment need more room.
const fitOptions = {
  padding: { top: "16px", x: "24px", bottom: "38px" },
  maxZoom: 1.1,
} satisfies FitViewOptions;
// Below this zoom captions collide. Only the explicit command goes further out.
const autoFitOptions = { ...fitOptions, minZoom: 0.45 };
// Widths at the largest scale the drawing uses while values are shown.
const labelWidth = (text: string) => 8 + 11 * text.length,
  transferLabelWidth = 156;
type Dragged = { unit: string; port: string; outward: boolean };
type Popover = { x: number; y: number; arc?: string; energy?: string };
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
  const locked = useStudioStore(isLocked);
  const stale = useStudioStore(isStale) && !preview;
  const unverified = useStudioStore(isUnverified);
  const report = useStudioStore((s) =>
    preview ? model?.diagnostics : s.diagnostics,
  );
  // Trade-off snapshots carry results only, so the live model declares these.
  const declared = useStudioStore((s) => s.projection?.topology?.canvas);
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
    selectedEnergyId,
    selectedArcId: selectedArc,
  } = state;
  const selection = selectionOf(state);
  const graph = useMemo(
    () => graphOf(model, unitSystem, manifest?.units),
    [model, unitSystem, manifest?.units],
  );
  const transfers = useMemo(
    () => transfersOf(declared, graph),
    [declared, graph],
  );
  const duties =
    manifest?.units
      ?.flatMap((u) => u.energy ?? [])
      .filter((e) => graph.units.some((u) => u.name === e.unit)) ?? [];
  const [popover, open] = useState<Popover | null>(null);
  function inspect(
    item: Pick<Popover, "arc" | "energy">,
    x: number,
    y: number,
  ) {
    const box = canvas.current!.getBoundingClientRect();
    setStudio(
      item.arc
        ? { selectedArcId: item.arc }
        : { selectedEnergyId: item.energy },
    );
    open({
      ...item,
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
  function moveStream(name: string, connection: Connection) {
    const previous = manual.current[name];
    delete manual.current[name];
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
    void patch(
      { op: "remove_arc", name },
      addStream(connection, name),
      ...layout,
    ).catch((error) => {
      if (previous) manual.current[name] = previous;
      showError(error);
    });
  }
  const deleting = useRef(false);
  function remove({ units, arcs }: Pick<MultiSelection, "units" | "arcs">) {
    if (deleting.current) return;
    deleting.current = true;
    const gone = new Set(units);
    const keys = [
      ...units,
      ...duties.filter((d) => gone.has(d.unit)).map(energyKey),
    ];
    const routes = [
      ...arcs,
      ...graph.arcs
        .filter((a) =>
          [a.source, a.destination].some((path) => gone.has(endpoint(path)[0])),
        )
        .map((a) => a.name),
    ];
    void deleteItems(
      { units, arcs },
      { positions: positionsRef.current, stream_routes: manual.current },
    )
      .then(() => {
        for (const key of keys) delete positionsRef.current[key];
        for (const name of routes) delete manual.current[name];
      })
      .catch(showError)
      .finally(() => {
        deleting.current = false;
      });
  }
  const resetPending = useRef(false);
  const [generation, relayout] = useState(0);
  const { fitView, screenToFlowPosition } = useReactFlow();
  const [busy, setBusy] = useState(false);
  const [arranged, setArranged] = useState(0);
  // Equipment already laid out. Anything new takes its saved position, even
  // after Auto-Layout has discarded the others.
  const known = useRef(new Set<string>());
  const canvas = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!canvas.current || typeof ResizeObserver === "undefined") return;
    let timer: number;
    const observer = new ResizeObserver(() => {
      clearTimeout(timer);
      timer = window.setTimeout(() => {
        void fitView(autoFitOptions);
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
      known.current.clear();
      setNodes([]);
      setBusy(false);
      return;
    }
    // The service publishes canvas edits directly and the planner nests initial positions.
    const saved = (model?.topology?.canvas ??
      model?.topology?.canvas_layout) as
      | { positions?: Layout["positions"]; stream_routes?: Layout["routes"] }
      | undefined;
    if (saved && !preview) {
      const positions = saved as Layout["positions"];
      for (const key of [
        ...shape.units.map((u) => u.name),
        ...shape.duties.map(energyKey),
      ]) {
        if (generation && known.current.has(key)) continue;
        const point = positions[key] ?? saved.positions?.[key];
        if (Number.isFinite(point?.x) && Number.isFinite(point?.y))
          positionsRef.current[key] ??= point;
      }
      for (const arc of shape.arcs) {
        if (generation && known.current.has(arc.name)) continue;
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
        const custom = preview ? {} : positionsRef.current;
        const placed = Object.fromEntries(
          shape.units.map((u) => [u.name, custom[u.name] ?? positions[u.name]]),
        );
        const energyNodes: EnergyFlowNode[] = shape.duties.map((e, i) => {
          const id = energyKey(e),
            parent = placed[e.unit];
          const offset = shape.duties
            .slice(0, i)
            .filter((d) => d.unit === e.unit && d.kind === e.kind).length;
          // A bottom port's stream leaves where the duty would otherwise sit.
          const drains = shape.units.some(
            (u) =>
              u.name === e.unit && u.ports.some((p) => p.side === "bottom"),
          );
          const position = custom[id] ?? {
            x: parent.x,
            y:
              parent.y +
              (e.kind === "work"
                ? -58 - offset * 30
                : (drains ? 134 : 84) + offset * 30),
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
          known.current = new Set([
            ...Object.keys(placed),
            ...shape.arcs.map((a) => a.name),
          ]);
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
        setArranged((n) => n + 1);
      })
      .catch((error) => {
        if (!controller.signal.aborted) showError(error);
      })
      .finally(() => {
        if (!controller.signal.aborted) setBusy(false);
      });
    return () => controller.abort();
  }, [structure, generation, setNodes, preview]);
  // Only once the new positions are drawn. Any sooner fits the previous ones.
  useEffect(() => {
    if (!arranged) return;
    const id = requestAnimationFrame(() => void fitView(autoFitOptions));
    return () => cancelAnimationFrame(id);
  }, [arranged, fitView]);
  const [connecting, setConnecting] = useState<Dragged>();
  // The dragged port keeps full strength so its stream has a visible origin.
  function targetsOf(unit: Unit, from: Dragged) {
    return unit.ports.flatMap(({ name }) => {
      if (unit.name === from.unit && name === from.port) return [name];
      const [source, target] = from.outward
        ? [from, { unit: unit.name, port: name }]
        : [{ unit: unit.name, port: name }, from];
      const problem = connectionProblem(
        graph,
        {
          source: source.unit,
          sourceHandle: source.port,
          target: target.unit,
          targetHandle: target.port,
        },
        reconnecting.current,
      );
      return problem ? [] : [name];
    });
  }
  const portsOn = (
    unit: string,
    links: Pick<Transfer, "source" | "destination">[],
  ) =>
    links
      .flatMap((l) => [l.source, l.destination])
      .map(endpoint)
      .filter(([name]) => name === unit)
      .map(([, port]) => port);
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
              connected: portsOn(u.name, graph.arcs),
              transferred: portsOn(u.name, transfers),
              targets: connecting && targetsOf(u, connecting),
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
    const id = requestAnimationFrame(() => void fitView(autoFitOptions));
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
  function arrange() {
    manual.current = {};
    positionsRef.current = {};
    relayout((g) => g + 1);
    resetPending.current = true;
  }
  useEffect(() => {
    if (!canvasCommand) return;
    setStudio({ canvasCommand: null });
    if (canvasCommand.kind === "fit") void fitView(fitOptions);
    else if (!locked && !busy) {
      if (canvasCommand.kind === "layout") arrange();
      else remove(selection);
    }
  }, [canvasCommand]);
  // Keyed to its item, so selecting that item on the way in never closes it.
  const inspecting =
    !!popover &&
    activeCenterTab === "Flowsheet" &&
    (popover.arc
      ? popover.arc === selectedArc
      : popover.energy === selectedEnergyId);
  useEffect(() => {
    if (popover && !inspecting) open(null);
  }, [popover, inspecting]);
  const problemShown = useRef<string | null>(null);
  const rejectConnection: OnConnectEnd = (_, end) => {
    setConnecting(undefined);
    const { fromHandle, toHandle, isValid } = end;
    if (isValid || !fromHandle || !toHandle) return;
    if (fromHandle.nodeId === toHandle.nodeId && fromHandle.id === toHandle.id)
      return;
    const [source, target] =
      fromHandle.type === "source"
        ? [fromHandle, toHandle]
        : [toHandle, fromHandle];
    const error = connectionProblem(
      graph,
      {
        source: source.nodeId,
        sourceHandle: source.id ?? null,
        target: target.nodeId,
        targetHandle: target.id ?? null,
      },
      reconnecting.current,
    );
    if (!error) return;
    problemShown.current = error;
    setStudio({ error });
  };
  // Keyed on what shapes a route, so results and overlays never move a stream.
  const placedKey = JSON.stringify(
      nodes.map(({ id, position, dragging }) => ({ id, position, dragging })),
    ),
    transferKey = JSON.stringify(transfers);
  const settled = useRef<{
    paths: Layout["routes"];
    labels: Record<string, LabelPlace>;
  }>({ paths: {}, labels: {} });
  const drawing = useMemo(() => {
    const shape: Graph & { duties: EnergyStreamInfo[] } = JSON.parse(structure);
    const links = [...shape.arcs, ...(JSON.parse(transferKey) as Transfer[])];
    const placed: Pick<CanvasNode, "id" | "position" | "dragging">[] =
      JSON.parse(placedKey);
    const at = Object.fromEntries(placed.map((n) => [n.id, n.position]));
    const moving = new Set(placed.filter((n) => n.dragging).map((n) => n.id));
    const shown = shape.duties.filter(
      (e) => showEnergyStreams && at[energyKey(e)] && at[e.unit],
    );
    const boxes = [
      ...shape.units.flatMap((u) =>
        at[u.name] ? unitBoxes(u, at[u.name]) : [],
      ),
      ...shown.map((e) => dutyBox(e.kind, at[energyKey(e)])),
    ];
    const dutyLines = shown.map((e) =>
      dutyLine(e.kind, at[energyKey(e)], at[e.unit]),
    );
    // A drag holds every stream that is not attached to the moving equipment
    // and leaves the search for a clear route until release.
    const held = links
      .filter(
        ({ name, source, destination }) =>
          moving.size &&
          settled.current.paths[name] &&
          ![source, destination].some((path) => moving.has(endpoint(path)[0])),
      )
      .map(({ name }) => name);
    const heldPaths = held.map((name) => [name, settled.current.paths[name]]);
    const paths = routeAll({
      units: shape.units,
      links,
      at,
      boxes,
      manual: Object.fromEntries(
        Object.entries(routes).filter(([id, r]) => r === manual.current[id]),
      ),
      preferred: { ...routes, ...Object.fromEntries(heldPaths) },
      duties: dutyLines,
      search: !moving.size,
    });
    if (moving.size) {
      const labels = Object.fromEntries(
        Object.entries(paths).map(([name, path]) => [
          name,
          held.includes(name) ? settled.current.labels[name] : placeLabel(path),
        ]),
      );
      return { paths, labels };
    }
    // What the automatic fit is sure to show.
    const bounds = {
      l: Math.min(...placed.map((n) => n.position.x)) - 20,
      t: Math.min(...placed.map((n) => n.position.y)) - 14,
      r: Math.max(...placed.map((n) => n.position.x)) + width + 20,
      b: Math.max(...placed.map((n) => n.position.y)) + height + 30,
    };
    const labels = placeLabels(
      paths,
      (name) =>
        shape.arcs.some((a) => a.name === name)
          ? labelWidth(streamLabel(name))
          : transferLabelWidth,
      { boxes, lines: [...Object.values(paths), ...dutyLines], bounds },
    );
    return (settled.current = { paths, labels });
  }, [structure, placedKey, routes, showEnergyStreams, transferKey]);
  const edges: (StreamFlowEdge | EnergyFlowEdge | TransferFlowEdge)[] =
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
          ends: [source, target].map((id) =>
            formatUnitName(id, graph.units.find((u) => u.name === id)?.type_id),
          ) as [string, string],
          inspect: (x, y) => inspect({ arc: a.name }, x, y),
          overlay:
            report?.arc_overlays?.[a.name] ??
            report?.arc_overlays?.["fs." + a.name],
          route: drawing.paths[a.name],
          labelAt: drawing.labels[a.name],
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
  for (const t of transfers) {
    const [source, sourceHandle] = endpoint(t.source),
      [target, targetHandle] = endpoint(t.destination);
    const ends = [source, target]
      .map((id) =>
        formatUnitName(id, graph.units.find((u) => u.name === id)?.type_id),
      )
      .join(" → ");
    edges.push({
      type: "transfer",
      id: t.name,
      ariaLabel: "Package transfer · " + ends,
      source,
      sourceHandle,
      target,
      targetHandle,
      selectable: false,
      focusable: false,
      reconnectable: false,
      deletable: false,
      data: {
        title: [ends, t.note, "Read-only"].filter(Boolean).join("\n"),
        route: drawing.paths[t.name],
        labelAt: drawing.labels[t.name],
      },
    });
  }
  const empty = isEmptyFlowsheet(model);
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
      data-stale={stale || undefined}
      data-unverified={unverified || undefined}
      data-connecting={connecting ? true : undefined}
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
        const { x, y } = screenToFlowPosition({ x: e.clientX, y: e.clientY });
        void addCatalogItem(
          { type_id },
          { x: x - width / 2, y: y - height / 2 },
          { positions: positionsRef.current, stream_routes: manual.current },
        ).catch(showError);
      }}
    >
      <ReactFlow<CanvasNode, StreamFlowEdge | EnergyFlowEdge | TransferFlowEdge>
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
            inspect({ energy: n.data.id }, event.clientX, event.clientY);
          }
        }}
        onEdgeDoubleClick={(event, e) => {
          if (e.type === "stream")
            inspect({ arc: e.id }, event.clientX, event.clientY);
        }}
        // Zooming would move the stream out from under its editor.
        zoomOnDoubleClick={false}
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
          if (e.type === "transfer") return;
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
        isValidConnection={(c) =>
          !connectionProblem(
            graph,
            {
              source: c.source,
              sourceHandle: c.sourceHandle ?? null,
              target: c.target,
              targetHandle: c.targetHandle ?? null,
            },
            reconnecting.current,
          )
        }
        onConnectStart={(_, { nodeId, handleId, handleType }) => {
          if (
            problemShown.current &&
            useStudioStore.getState().error === problemShown.current
          )
            setStudio({ error: null });
          problemShown.current = null;
          if (nodeId && handleId)
            setConnecting({
              unit: nodeId,
              port: handleId,
              outward: handleType === "source",
            });
        }}
        onConnectEnd={rejectConnection}
        onClickConnectEnd={rejectConnection}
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
          moveStream(edge.id, c);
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
            remove({ units: [], arcs: [edge.id] });
          }
        }}
        minZoom={0.08}
        maxZoom={2}
      >
        <Background gap={20} size={1.15} color="var(--grid)" />
        <LabelScale canvas={canvas} />
        {!empty && (
          <Controls showInteractive={false} fitViewOptions={fitOptions} />
        )}
        {graph.units.length > 20 && (
          <MiniMap
            pannable
            zoomable
            nodeColor="var(--pipe)"
            maskColor="var(--mask)"
            style={{ width: 132, height: 84 }}
          />
        )}
        {!empty && (
          <Panel position="top-left">
            <button
              disabled={busy || !units.length || locked}
              onClick={arrange}
            >
              <Network />
              {busy ? "Routing…" : "Auto-Layout"}
            </button>
          </Panel>
        )}
        {preview && (
          <Panel position="top-center">
            <button className="preview" onClick={() => previewSnapshot(null)}>
              Viewing a read-only trade-off snapshot — Exit Preview
            </button>
          </Panel>
        )}
      </ReactFlow>
      {popover && inspecting && (
        <StreamPopover
          key={popover.arc ?? popover.energy}
          x={popover.x}
          y={popover.y}
          close={() => open(null)}
        />
      )}
      {!model && <div className="empty">Waiting for model</div>}
      {empty && <StartSurface />}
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
