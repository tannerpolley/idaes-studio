import { useSelection } from "../../canvas/StreamPopover";
import { energyName, endpoint } from "../../canvas/graph";
import { catalogName } from "../../utils/catalogNames";
import {
  formatStreamName,
  formatUnitName,
  label,
  packageLabel,
  measurement,
} from "../../utils/engineeringFormat";
import { patch, setStudio, showError } from "../../state/studioStore";
export default function GeneralSheet() {
  const { model, unit, details, energy, arc, graph, locked, duties } =
    useSelection();
  const rows: Record<string, string | number> = {};
  if (unit) {
    rows.Name = formatUnitName(unit.name, unit.type_id);
    rows["Equipment Type"] = catalogName(details?.type_id ?? unit.type_id);
    rows["Property Package"] = details?.property_package
      ? packageLabel(details.property_package)
      : "—";
    rows["Reaction Package"] = details?.reaction_package
      ? packageLabel(details.reaction_package)
      : "—";
    for (const [key, value] of Object.entries(details?.config ?? {}))
      if (typeof value === "boolean") rows[label(key)] = value ? "Yes" : "No";
  } else if (arc) {
    rows.Name = formatStreamName(arc.name);
    rows.From = formatUnitName(endpoint(arc.source)[0]);
    rows.To = formatUnitName(endpoint(arc.destination)[0]);
    const fraction = arc.stream?.values?.vapor_frac;
    rows.Phase =
      fraction == null
        ? "—"
        : fraction === 1
          ? "Vapor"
          : fraction === 0
            ? "Liquid"
            : "Vapor / Liquid";
    rows["Vapor Fraction"] = measurement(fraction);
  } else if (energy) {
    rows.Kind = energyName(energy);
    rows["Attached Equipment"] = formatUnitName(energy.unit);
  } else {
    const name = model?.topology?.name;
    rows.Name = typeof name === "string" ? label(name) : "Flowsheet";
    rows.Mode = model?.mode === "optimize" ? "Optimization" : "Simulation";
    rows.Equipment = graph.units.length;
    rows["Material Streams"] = graph.arcs.length;
    rows["Energy Streams"] = duties.length;
  }
  return (
    <div className="sp property-sheet">
      {Object.entries(rows).map(([key, value]) => (
        <div className="property-row" key={key}>
          <span>{key}</span>
          <strong>{value}</strong>
        </div>
      ))}
      {unit && (
        <button
          disabled={locked}
          onClick={() =>
            void patch({ op: "remove_unit", name: unit.name })
              .then(() => setStudio({ selectedUnitId: null }))
              .catch(showError)
          }
        >
          Delete Equipment
        </button>
      )}
    </div>
  );
}
