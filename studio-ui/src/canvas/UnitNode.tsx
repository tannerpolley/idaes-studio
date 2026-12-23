import { formatUnitName, label, qualified } from "../utils/engineeringFormat";
import { catalogName } from "../utils/catalogNames";
import { useStudioStore } from "../state/studioStore";
import {
  Fragment,
  useId,
  useLayoutEffect,
  useRef,
  type CSSProperties,
} from "react";
import { Handle, Position, type Node, type NodeProps } from "@xyflow/react";
import { equipment } from "./icons";
import { height, width, offset, type Unit } from "./graph";
export type UnitFlowNode = Node<Unit, "unit">;
const sides = {
  left: Position.Left,
  right: Position.Right,
  top: Position.Top,
  bottom: Position.Bottom,
};
function count(names: string[], members?: Set<string>) {
  return members?.size
    ? new Set(names.filter((name) => members.has(name))).size
    : names.length;
}
export function UnitNode({ data: u, selected }: NodeProps<UnitFlowNode>) {
  const prefix = useId().replace(/[^a-z0-9]/gi, "");
  const svg = equipment(u.icon || u.type_id)
    .replaceAll('id="', 'id="' + prefix)
    .replaceAll("url(#", "url(#" + prefix);
  const {
    uc = [],
    oc = [],
    active_bounds = [],
    max_residual,
  } = u.overlay ?? {};
  const ucCount = count(uc, u.members?.uc);
  const ocCount = count(oc, u.members?.oc);
  const hasResult = useStudioStore(
    (s) => s.solveStatus !== null && !s.paretoPreviewSnapshot,
  );
  const heat =
    hasResult && max_residual && max_residual > 1e-6
      ? max_residual > 1e-3
        ? "high"
        : "moderate"
      : undefined;
  const symbol = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const root = symbol.current?.querySelector("svg");
    if (!root?.getBBox) return;
    const { x, y, width, height } = root.getBBox();
    if (width && height) {
      const scale = Math.min(
        root.clientWidth / (width + 4),
        root.clientHeight / (height + 4),
      );
      symbol.current?.parentElement?.style.setProperty(
        "--body-radius",
        (width * scale) / 2 + "px",
      );
      root.setAttribute(
        "viewBox",
        [x - 2, y - 2, width + 4, height + 4].join(" "),
      );
    }
  }, [svg]);
  const readings = Object.entries(u.kpis ?? {})
    .slice(0, 2)
    .map(([k, v]) =>
      typeof v === "number"
        ? label(k) + " " + Number(v.toPrecision(4))
        : (v ?? "—"),
    );
  const bottom = u.ports.some((p) => p.side === "bottom");
  return (
    <article
      className={[
        "unit",
        selected && "selected",
        uc.length && "under",
        oc.length && "over",
        bottom && "side-label",
        u.ports.every((p) => p.role === "inlet") && "terminal",
      ]
        .filter(Boolean)
        .join(" ")}
      style={{ width, height }}
      title={heat ? "Residual " + max_residual : catalogName(u.type_id)}
    >
      {u.power && (
        <Handle
          type="target"
          id="power"
          position={Position.Bottom}
          isConnectable={false}
          className="power-anchor"
        />
      )}
      <svg className="nozzles" width={width} height={height}>
        {u.ports.map((p) => {
          const f = offset(u.ports, p);
          const vertical = p.side === "top" || p.side === "bottom";
          const x = vertical ? width * f : p.side === "left" ? 0 : width;
          const y = !vertical ? height * f : p.side === "top" ? 0 : height;
          return (
            <line
              key={p.name}
              x1={x}
              y1={y}
              x2={vertical ? x : width / 2}
              y2={vertical ? height / 2 : y}
            />
          );
        })}
      </svg>
      {heat && <div className={"unit-residual-ring " + heat} />}
      <div
        ref={symbol}
        className="symbol"
        dangerouslySetInnerHTML={{ __html: svg }}
      />
      <div className="unit-caption">
        <header>
          <b>
            {formatUnitName(u.name, u.type_id)}
            {u.converged && <i className="dot" title="Converged" />}
          </b>
        </header>
        <footer
          style={
            { "--characters": readings.join(" · ").length } as CSSProperties
          }
        >
          {readings.map((reading, i) => (
            <Fragment key={i}>
              {i > 0 && " · "}
              <span>{reading}</span>
            </Fragment>
          ))}
        </footer>
      </div>
      <div className="badges">
        {u.origin === "code" && (
          <small title="Custom equipment">Custom Model</small>
        )}
        {!!ucCount && (
          <span title={uc.map(qualified).join("\n")} className="uc">
            Under · {ucCount}
          </span>
        )}
        {!!ocCount && (
          <span title={oc.map(qualified).join("\n")} className="oc">
            Over · {ocCount}
          </span>
        )}
        {!!active_bounds.length && (
          <span className="kkt" title={active_bounds.map(qualified).join("\n")}>
            Limits {active_bounds.length}
          </span>
        )}
      </div>
      {u.client && <span className="pulse">AI Assistant</span>}
      {u.ports.map((p) => {
        const axis = p.side === "left" || p.side === "right" ? "top" : "left";
        const peers = u.ports.filter((other) => other.side === p.side).length;
        const spacing = (axis === "top" ? height : width) / (peers + 1);
        return (
          <Handle
            key={p.name}
            id={p.name}
            title={label(p.name)}
            className={[
              u.connected?.includes(p.name) || u.transferred?.includes(p.name)
                ? "attached"
                : "port-arrow",
              u.targets &&
                (u.targets.includes(p.name) ? "compatible" : "incompatible"),
            ]
              .filter(Boolean)
              .join(" ")}
            type={p.role === "inlet" ? "target" : "source"}
            position={sides[p.side]}
            style={
              {
                [axis]: offset(u.ports, p) * 100 + "%",
                [p.side]: 0,
                transform:
                  axis === "top" ? "translateY(-50%)" : "translateX(-50%)",
                // An enlarged target must not reach a neighbour's centre.
                "--port-room": 2 * spacing - 6 + "px",
              } as CSSProperties
            }
          >
            <svg viewBox="0 0 20 20" aria-hidden="true">
              <path d="M1 9h9V4l9 6-9 6v-5H1Z" />
            </svg>
          </Handle>
        );
      })}
    </article>
  );
}
