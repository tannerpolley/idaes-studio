import { useSelection } from "../../canvas/StreamPopover";
import { energyName } from "../../canvas/graph";
import { formatUnitName, label } from "../../utils/engineeringFormat";
import { formatQuantity } from "../../utils/unitSystem";
import { setStudio, useStudioStore } from "../../state/studioStore";
export default function ThermalSheet() {
  const { unit, arc, energy, duties, model, system } = useSelection();
  const report = useStudioStore((s) =>
    s.paretoPreviewSnapshot
      ? model?.diagnostics
      : (s.diagnostics ?? model?.diagnostics),
  );
  if (arc)
    return (
      <div className="sp property-sheet">
        {["enth_mol", "enth_mass", "flow_mass", "flow_mol"].map((k) => (
          <div className="property-row" key={k}>
            {label(k)}
            <strong>
              {formatQuantity(
                arc.stream?.values?.[k],
                arc.stream?.units?.[k],
                system,
              )}
            </strong>
          </div>
        ))}
      </div>
    );
  const overlay =
    unit &&
    (report?.unit_overlays?.[unit.name] ??
      report?.unit_overlays?.["fs." + unit.name]);
  const bounds =
    overlay?.active_bounds ??
    model?.variables
      ?.filter(
        (v) => v.active_bound && v.name.startsWith("fs." + unit?.name + "."),
      )
      .map((v) => v.name) ??
    [];
  return (
    <div className="sp property-sheet">
      <h3>{energy ? "Current Value" : "Energy Streams"}</h3>
      {duties
        .filter((e) =>
          energy ? e.id === energy.id : !unit || e.unit === unit.name,
        )
        .map((e) => {
          const v = model?.variables?.find((v) => v.name === e.variable);
          return (
            <button
              key={e.id}
              onClick={() =>
                setStudio({
                  selectedEnergyId: e.id,
                  activeRightTab: "Calculation Parameters",
                })
              }
            >
              {!unit && formatUnitName(e.unit) + " · "}
              {energyName(e)} ·{" "}
              {formatQuantity(v?.value, v?.units ?? "W", system)}
            </button>
          );
        })}
      {unit && (
        <>
          {Object.entries(unit.kpis ?? {}).map(([k, value]) => (
            <div className="property-row" key={k}>
              {(
                { T: "Temperature", P: "Pressure", F: "Molar Flow" } as Record<
                  string,
                  string
                >
              )[k] ?? label(k)}
              <strong>{value ?? "—"}</strong>
            </div>
          ))}
          <h3>Diagnostics</h3>
          <div>Underconstrained · {overlay?.uc?.length ?? 0}</div>
          <div>Overconstrained · {overlay?.oc?.length ?? 0}</div>
          <h3>Active Bounds · {bounds.length}</h3>
          {bounds.map((b) => (
            <div key={b}>{label(b)}</div>
          ))}
        </>
      )}
    </div>
  );
}
