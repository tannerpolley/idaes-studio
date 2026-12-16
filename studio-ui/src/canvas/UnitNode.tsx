import { useId } from "react";
import { Handle, Position, type Node, type NodeProps } from "@xyflow/react";
import { iconFor } from "./icons";
import { offset, type Unit } from "./graph";
export type UnitFlowNode = Node<Unit, "unit">;
const sides = {
  left: Position.Left,
  right: Position.Right,
  top: Position.Top,
  bottom: Position.Bottom,
};
export function UnitNode({ data: u, selected }: NodeProps<UnitFlowNode>) {
  const prefix = useId().replace(/[^a-z0-9]/gi, "");
  const svg = iconFor(u.icon || u.type_id)
    .replaceAll('id="', 'id="' + prefix)
    .replaceAll("url(#", "url(#" + prefix);
  const {
    uc = [],
    oc = [],
    active_bounds = [],
    max_residual,
  } = u.overlay ?? {};
  const heat =
    max_residual && max_residual > 1e-6
      ? max_residual > 1e-3
        ? "var(--oc)"
        : "var(--uc)"
      : undefined;
  const type = u.type_id.split(":").pop();
  return (
    <article
      className={[
        "unit",
        selected && "selected",
        uc.length && "under",
        oc.length && "over",
      ]
        .filter(Boolean)
        .join(" ")}
      style={{
        boxShadow: heat
          ? "0 0 0 4px color-mix(in srgb," + heat + " 45%,transparent)"
          : undefined,
      }}
      title={heat ? "Residual " + max_residual : undefined}
    >
      <header>
        <b>{u.name}</b>
        {u.origin === "code" && <small title={u.source}>code</small>}
        {u.converged && <i className="dot" title="Converged" />}
      </header>
      <div className="symbol" dangerouslySetInnerHTML={{ __html: svg }} />
      <div className="unitType" title={u.type_id}>
        {type}
      </div>
      <footer>
        {Object.entries(u.kpis ?? {})
          .slice(0, 3)
          .map(([k, v]) => (
            <span key={k}>
              {k}{" "}
              {typeof v === "number" ? Number(v.toPrecision(4)) : (v ?? "—")}
            </span>
          ))}
      </footer>
      <div className="badges">
        {!!uc.length && (
          <span title={uc.join("\n")} className="uc">
            +{uc.length} uc
          </span>
        )}
        {!!oc.length && (
          <span title={oc.join("\n")} className="oc">
            +{oc.length} oc
          </span>
        )}
        {!!active_bounds.length && (
          <span className="kkt" title={active_bounds.join("\n")}>
            KKT {active_bounds.length}
          </span>
        )}
      </div>
      {u.client && <span className="pulse">MCP:{u.client}</span>}
      {u.ports.map((p) => {
        const axis = p.side === "left" || p.side === "right" ? "top" : "left";
        return (
          <Handle
            key={p.name}
            id={p.name}
            title={p.name}
            type={p.role === "inlet" ? "target" : "source"}
            position={sides[p.side]}
            style={{ [axis]: offset(u.ports, p) * 100 + "%" }}
          />
        );
      })}
    </article>
  );
}
