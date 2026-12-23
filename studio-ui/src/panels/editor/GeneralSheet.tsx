import type { ReactNode } from "react";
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
import { deleteItems } from "../../state/build";
import { focusUnit, runNoticeAction } from "../../state/navigation";
import { showError } from "../../state/studioStore";

export default function GeneralSheet() {
  const { model, unit, details, energy, arc, graph, locked, duties } =
    useSelection();
  const rows: Array<{ key: string; value: ReactNode }> = [];

  if (unit) {
    rows.push({
      key: "Name",
      value: formatUnitName(unit.name, unit.type_id),
    });
    rows.push({
      key: "Equipment Type",
      value: catalogName(details?.type_id ?? unit.type_id),
    });
    rows.push({
      key: "Property Package",
      value: (
        <button
          type="button"
          className="sheet-link"
          title="Open Compounds & Thermodynamics"
          onClick={() => runNoticeAction("thermodynamics")}
        >
          {details?.property_package
            ? packageLabel(details.property_package)
            : "Set up"}
        </button>
      ),
    });
    rows.push({
      key: "Reaction Package",
      value: (
        <button
          type="button"
          className="sheet-link"
          title="Open Compounds & Thermodynamics"
          onClick={() => runNoticeAction("thermodynamics")}
        >
          {details?.reaction_package
            ? packageLabel(details.reaction_package)
            : "None"}
        </button>
      ),
    });
    for (const [key, value] of Object.entries(details?.config ?? {})) {
      if (typeof value === "boolean") {
        rows.push({ key: label(key), value: value ? "Yes" : "No" });
      }
    }
  } else if (arc) {
    const [srcUnit] = endpoint(arc.source);
    const [dstUnit] = endpoint(arc.destination);
    rows.push({ key: "Name", value: formatStreamName(arc.name) });
    rows.push({
      key: "From",
      value: (
        <button
          type="button"
          className="sheet-link"
          onClick={() => focusUnit(srcUnit)}
        >
          {formatUnitName(srcUnit)}
        </button>
      ),
    });
    rows.push({
      key: "To",
      value: (
        <button
          type="button"
          className="sheet-link"
          onClick={() => focusUnit(dstUnit)}
        >
          {formatUnitName(dstUnit)}
        </button>
      ),
    });
    const fraction = arc.stream?.values?.vapor_frac;
    rows.push({
      key: "Phase",
      value:
        fraction == null
          ? "—"
          : fraction === 1
            ? "Vapor"
            : fraction === 0
              ? "Liquid"
              : "Vapor / Liquid",
    });
    rows.push({ key: "Vapor Fraction", value: measurement(fraction) });
  } else if (energy) {
    rows.push({ key: "Kind", value: energyName(energy) });
    rows.push({
      key: "Attached Equipment",
      value: (
        <button
          type="button"
          className="sheet-link"
          onClick={() => focusUnit(energy.unit)}
        >
          {formatUnitName(energy.unit)}
        </button>
      ),
    });
  } else {
    const name = model?.topology?.name;
    rows.push({
      key: "Name",
      value: typeof name === "string" ? label(name) : "Flowsheet",
    });
    rows.push({
      key: "Mode",
      value: model?.mode === "optimize" ? "Optimization" : "Simulation",
    });
    rows.push({ key: "Equipment", value: graph.units.length });
    rows.push({ key: "Material Streams", value: graph.arcs.length });
    rows.push({ key: "Energy Streams", value: duties.length });
  }

  return (
    <div className="sp property-sheet">
      {rows.map(({ key, value }) => (
        <div className="property-row" key={key}>
          <span>{key}</span>
          <strong>{value}</strong>
        </div>
      ))}
      {unit && (
        <button
          type="button"
          className="sheet-danger"
          disabled={locked}
          onClick={() =>
            void deleteItems({ units: [unit.name], arcs: [] }).catch(showError)
          }
        >
          Delete Equipment
        </button>
      )}
    </div>
  );
}
