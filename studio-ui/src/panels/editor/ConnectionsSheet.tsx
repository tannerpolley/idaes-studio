import { useSelection } from "../../canvas/StreamPopover";
import { useState } from "react";
import { endpoint, type Arc } from "../../canvas/graph";
import {
  formatStreamName,
  nextStreamName,
  formatUnitName,
  label,
} from "../../utils/engineeringFormat";
import { focusStream, focusUnit } from "../../state/navigation";
import { patch, showError } from "../../state/studioStore";

function portName(path: string) {
  const [id, port] = endpoint(path);
  return formatUnitName(id) + " · " + label(port);
}

const selectStream = (a: Arc) => (
  <button type="button" onClick={() => focusStream(a.name)}>
    {formatStreamName(a.name)}
  </button>
);

const selectPortUnit = (path: string) => {
  const [id] = endpoint(path);
  return (
    <button
      type="button"
      className="sheet-link connection-unit"
      onClick={() => focusUnit(id)}
    >
      {portName(path)}
    </button>
  );
};

export default function ConnectionsSheet() {
  const { unit, energy, arc, graph, equipment, locked } = useSelection();
  const ports = graph.units.flatMap((u) =>
    (
      equipment.find((d) => d.name === u.name)?.ports ??
      u.ports.map((p) => ({ name: p.name, direction: p.role }))
    ).map((p) => ({ ...p, unit: u.name, path: u.name + "." + p.name })),
  );
  const connected = (path: string) =>
    graph.arcs.find((a) =>
      [a.source, a.destination].some((p) => endpoint(p).join(".") === path),
    );
  if (energy)
    return (
      <div className="sp property-sheet">
        <div className="property-row">
          <span>Attached to</span>
          <strong>
            <button
              type="button"
              className="sheet-link"
              onClick={() => focusUnit(energy.unit)}
            >
              {formatUnitName(energy.unit)}
            </button>
          </strong>
        </div>
      </div>
    );
  if (arc)
    return (
      <Reconnect
        key={JSON.stringify([arc.name, arc.source, arc.destination])}
        arc={arc}
        locked={locked}
        ports={ports.filter(
          (p) => !connected(p.path) || connected(p.path) === arc,
        )}
      />
    );
  if (!unit)
    return (
      <div className="sp property-sheet">
        {graph.arcs.map((a) => (
          <div className="entry" key={a.name}>
            {selectStream(a)}
            <div className="connection-endpoints">
              {selectPortUnit(a.source)}
              <span>→</span>
              {selectPortUnit(a.destination)}
            </div>
          </div>
        ))}
      </div>
    );
  return (
    <div className="sp property-sheet">
      {ports
        .filter((p) => p.unit === unit.name)
        .map((p) => {
          const stream = connected(p.path),
            out = p.direction === "outlet";
          const free = ports.filter(
            (q) =>
              p.unit !== q.unit &&
              p.direction !== q.direction &&
              !connected(q.path),
          );
          return (
            <div className="entry" key={p.path}>
              <strong>
                {label(p.name)} · {out ? "Outlet" : "Inlet"}
              </strong>
              {stream ? (
                <>
                  <div className="line">
                    {selectStream(stream)}
                    <button
                      type="button"
                      disabled={locked}
                      onClick={() =>
                        void patch({
                          op: "remove_arc",
                          name: stream.name,
                        }).catch(showError)
                      }
                    >
                      Disconnect
                    </button>
                  </div>
                  {selectPortUnit(out ? stream.destination : stream.source)}
                </>
              ) : free.length ? (
                <form
                  onSubmit={(ev) => {
                    ev.preventDefault();
                    const other = String(
                      new FormData(ev.currentTarget).get("port"),
                    );
                    void patch({
                      op: "add_arc",
                      name: nextStreamName(graph.arcs),
                      source: out ? p.path : other,
                      destination: out ? other : p.path,
                    }).catch(showError);
                  }}
                >
                  <select
                    name="port"
                    aria-label={"Connect " + label(p.name)}
                    disabled={locked}
                  >
                    {free.map((q) => (
                      <option key={q.path} value={q.path}>
                        {portName(q.path)}
                      </option>
                    ))}
                  </select>
                  <button disabled={locked}>Connect</button>
                </form>
              ) : (
                <p>No available connections</p>
              )}
            </div>
          );
        })}
    </div>
  );
}

function Reconnect({
  arc,
  ports,
  locked,
}: {
  arc: Arc;
  ports: { direction: string; path: string }[];
  locked: boolean;
}) {
  const original = {
    source: endpoint(arc.source).join("."),
    destination: endpoint(arc.destination).join("."),
  };
  const [pair, set] = useState(original);
  return (
    <div className="sp property-sheet">
      {(["source", "destination"] as const).map((side) => (
        <label key={side}>
          {side === "source" ? "Source port" : "Destination port"}
          <select
            value={pair[side]}
            disabled={locked}
            onChange={(e) => set({ ...pair, [side]: e.target.value })}
          >
            {ports
              .filter(
                (p) => p.direction === (side === "source" ? "outlet" : "inlet"),
              )
              .map((p) => (
                <option key={p.path} value={p.path}>
                  {portName(p.path)}
                </option>
              ))}
          </select>
        </label>
      ))}
      <button
        type="button"
        disabled={
          locked ||
          (pair.source === original.source &&
            pair.destination === original.destination) ||
          endpoint(pair.source)[0] === endpoint(pair.destination)[0]
        }
        onClick={() =>
          void patch(
            { op: "remove_arc", name: arc.name },
            { op: "add_arc", name: arc.name, ...pair },
          ).catch(showError)
        }
      >
        Reconnect
      </button>
    </div>
  );
}
