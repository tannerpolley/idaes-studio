import { useSelection } from "../../canvas/StreamPopover";
import { energyName } from "../../canvas/graph";
import { formatUnitName, label } from "../../utils/engineeringFormat";
import { formatQuantity, type UnitSystem } from "../../utils/unitSystem";
import { openRef, runNoticeAction } from "../../state/navigation";
import { isStale, setStudio, useStudioStore } from "../../state/studioStore";
import { ResultsNotice } from "../workspace/ResultsNotice";
import { resultsNote } from "../workspace/StreamTable";

const kpiLabels: Record<string, string> = {
  T: "Temperature",
  P: "Pressure",
  F: "Molar Flow",
  Q: "Heat Duty",
  W: "Shaft Work",
};

const kpiUnits: Record<string, string | null> = {
  T: "K",
  temperature: "K",
  T_in: "K",
  T_out: "K",
  P: "Pa",
  pressure: "Pa",
  P_in: "Pa",
  P_out: "Pa",
  deltaP: "Pa",
  pressure_drop: "Pa",
  F: "mol/s",
  flow_mol: "mol/s",
  flow_mass: "kg/s",
  flow_vol: "m**3/s",
  Q: "W",
  heat: "W",
  heat_duty: "W",
  duty: "W",
  W: "W",
  work: "W",
  work_mechanical: "W",
  power: "W",
  enth_mol: "J/mol",
  enth_mass: "J/kg",
  area: "m**2",
};

const energyKeys = new Set([
  "Q",
  "heat",
  "heat_duty",
  "duty",
  "W",
  "work",
  "work_mechanical",
  "power",
]);

function formatKpiValue(
  key: string,
  value: string | number | null | undefined,
  system: UnitSystem,
  hasSolved: boolean,
) {
  if (value == null || value === "") return "—";
  if (typeof value === "number") {
    if (!hasSolved && energyKeys.has(key) && value === 0) return "—";
    return formatQuantity(value, kpiUnits[key] ?? null, system);
  }
  const trimmed = value.trim();
  if (/^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(trimmed)) {
    const num = Number(trimmed);
    if (Number.isFinite(num)) {
      if (!hasSolved && energyKeys.has(key) && num === 0) return "—";
      return formatQuantity(num, kpiUnits[key] ?? null, system);
    }
  }
  return value;
}

export default function ThermalSheet() {
  const { unit, arc, energy, duties, model, system } = useSelection();
  const stale = useStudioStore(isStale);
  const outdated = useStudioStore((s) => isStale(s) || !!resultsNote(s));
  const hasSolved = useStudioStore(
    (s) =>
      s.resultsRev != null ||
      s.solveStatus === "converged" ||
      s.lastSolve?.status === "converged",
  );
  const report = useStudioStore((s) =>
    s.paretoPreviewSnapshot
      ? model?.diagnostics
      : (s.diagnostics ?? model?.diagnostics),
  );

  const staleNotice = stale ? (
    <div className="stale-notice" role="status">
      Results out of date — edited since last solve
    </div>
  ) : (
    <ResultsNotice />
  );

  if (arc)
    return (
      <div className="sp property-sheet" data-outdated={outdated}>
        {staleNotice}
        {["enth_mol", "enth_mass", "flow_mass", "flow_mol"].map((k) => (
          <div className="property-row" key={k}>
            <span>{label(k)}</span>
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
  const ucCount = overlay?.uc?.length ?? 0;
  const ocCount = overlay?.oc?.length ?? 0;

  return (
    <div className="sp property-sheet" data-outdated={outdated}>
      {staleNotice}
      <h3>{energy ? "Current Value" : "Energy Streams"}</h3>
      <div className="duty-list">
        {duties
          .filter((e) =>
            energy ? e.id === energy.id : !unit || e.unit === unit.name,
          )
          .map((e) => {
            const v = model?.variables?.find((v) => v.name === e.variable);
            const hideUnsolvedZero =
              !hasSolved &&
              !v?.fixed &&
              (v?.value == null || v.value === 0);
            const readout = hideUnsolvedZero
              ? "—"
              : formatQuantity(v?.value, v?.units ?? "W", system);
            return (
              <button
                type="button"
                key={e.id}
                onClick={() =>
                  setStudio({
                    selectedEnergyId: e.id,
                    activeRightTab: "Calculation Parameters",
                  })
                }
              >
                {!unit && formatUnitName(e.unit) + " · "}
                {energyName(e)} · {readout}
              </button>
            );
          })}
      </div>
      {unit && (
        <>
          {Object.entries(unit.kpis ?? {}).map(([k, value]) => (
            <div className="property-row" key={k}>
              <span>{kpiLabels[k] ?? label(k)}</span>
              <strong>{formatKpiValue(k, value, system, hasSolved)}</strong>
            </div>
          ))}
          <h3>Diagnostics</h3>
          <div className="dm-badges">
            <button
              type="button"
              className={"dm-badge" + (ucCount > 0 ? " uc" : "")}
              onClick={() => runNoticeAction("diagnostics")}
            >
              Underconstrained · {ucCount}
            </button>
            <button
              type="button"
              className={"dm-badge" + (ocCount > 0 ? " oc" : "")}
              onClick={() => runNoticeAction("diagnostics")}
            >
              Overconstrained · {ocCount}
            </button>
          </div>
          <h3>Active Bounds · {bounds.length}</h3>
          {bounds.length > 0 && (
            <div className="bound-links">
              {bounds.map((b) => (
                <button
                  type="button"
                  key={b}
                  className="sheet-link"
                  onClick={() => openRef({ kind: "variable", name: b })}
                >
                  {label(b)}
                </button>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}
