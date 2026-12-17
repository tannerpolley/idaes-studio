import {
  setStudio,
  useStudioStore,
  visibleProjection,
  type StudioState,
} from "../../state/studioStore";
import {
  label,
  formatStreamName,
  formatUnitName,
} from "../../utils/engineeringFormat";
import { displayUnit, formatQuantity, toDisplay } from "../../utils/unitSystem";
import "./workspace.css";

export function duties(s: StudioState) {
  const variables = new Map(
    visibleProjection(s)?.variables?.map((v) => [v.name, v]),
  );
  return (
    s.manifest?.units?.flatMap(
      (u) =>
        u.energy?.map((e) => {
          const v = variables.get(e.variable) ?? variables.get(e.target);
          return {
            id: e.id,
            equipment: formatUnitName(e.unit, u.type_id),
            kind: e.kind === "heat" ? "Heat Duty" : "Shaft Work",
            value: formatQuantity(v?.value, v?.units ?? "W", s.unitSystem),
          };
        }) ?? [],
    ) ?? []
  );
}
function matrix(s: StudioState) {
  const streams = (visibleProjection(s)?.streams ?? []).filter(
    (st) => st.source !== st.destination,
  );
  const components = new Set(
    streams.flatMap((st) =>
      Object.keys(st.values ?? {}).filter((k) =>
        /^(mole_frac|mass_frac|flow_mass|conc_mass)_comp\[/.test(k),
      ),
    ),
  );
  const rows = [
    ["temperature", "Temperature", "K"],
    ["pressure", "Pressure", "Pa"],
    ["flow_mol", "Molar Flow", "mol/s"],
    ["flow_mass", label("flow_mass"), "kg/s"],
    ["flow_vol", label("flow_vol"), "m³/s"],
    ["enth_mass", label("enth_mass"), "J/kg"],
    ["vapor_frac", "Vapor Fraction", ""],
    ["enth_mol", "Molar Enthalpy", "J/mol"],
    ...Array.from(components, (k) => [
      k,
      label(k),
      k.startsWith("flow_mass")
        ? "kg/s"
        : k.startsWith("conc_mass")
          ? "kg/m³"
          : "",
    ]),
  ].map(([key, title, base]) => {
    const raw = streams.find((st) => st.units?.[key])?.units?.[key] ?? base;
    const unit = displayUnit(raw, s.unitSystem);
    const values = streams.map((st) => {
      const value = st.values?.[key];
      return value == null
        ? "—"
        : String(
            Number(
              toDisplay(
                value,
                st.units?.[key] ?? raw,
                s.unitSystem,
              ).toPrecision(5),
            ),
          );
    });
    return { key, title, unit, values };
  });
  return {
    streams,
    rows: rows.filter((row) => row.values.some((v) => v !== "—")),
  };
}
export function streamCSV(s: StudioState) {
  const { streams, rows } = matrix(s);
  const energy = duties(s);
  return [
    [
      "Stream",
      ...rows.map((r) =>
        r.unit === "—" ? r.title : r.title + " (" + r.unit + ")",
      ),
    ],
    ...streams.map((st, i) => [
      formatStreamName(st.name),
      ...rows.map((r) => r.values[i]),
    ]),
    ...(energy.length
      ? [
          [],
          ["Energy Streams", "Type", "Duty"],
          ...energy.map((d) => [d.equipment, d.kind, d.value]),
        ]
      : []),
  ]
    .map((row) =>
      row
        .map((cell) =>
          /[",\r\n]/.test(cell) ? '"' + cell.replaceAll('"', '""') + '"' : cell,
        )
        .join(","),
    )
    .join("\r\n");
}
export function exportTable() {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(
    new Blob([streamCSV(useStudioStore.getState())], {
      type: "text/csv;charset=utf-8",
    }),
  );
  a.download = "Stream Table.csv";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
export default function StreamTable() {
  const s = useStudioStore();
  const { streams, rows } = matrix(s),
    energy = duties(s);
  function select(name: string) {
    setStudio({ selectedArcId: name.replace(/^fs\./, "") });
  }
  return (
    <article className="engineering-sheet">
      <header>
        <h2>Material Streams</h2>
        <button onClick={exportTable}>Export Table (CSV)</button>
      </header>
      {streams.length ? (
        <div className="matrix">
          <table>
            <thead>
              <tr>
                <th>Property</th>
                <th>Unit</th>
                {streams.map((st) => (
                  <th key={st.name}>
                    <button
                      aria-pressed={
                        s.selectedArcId === st.name.replace(/^fs\./, "")
                      }
                      onClick={() => select(st.name)}
                    >
                      {formatStreamName(st.name)}
                    </button>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.key}>
                  <th>{r.title}</th>
                  <td>{r.unit}</td>
                  {r.values.map((v, i) => (
                    <td
                      key={streams[i].name}
                      data-selected={
                        s.selectedArcId === streams[i].name.replace(/^fs\./, "")
                      }
                      onClick={() => select(streams[i].name)}
                    >
                      {v}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p>No material streams.</p>
      )}
      <h3>Energy Streams</h3>
      {energy.length ? (
        <table className="energy-table">
          <thead>
            <tr>
              <th>Equipment</th>
              <th>Type</th>
              <th>Duty</th>
            </tr>
          </thead>
          <tbody>
            {energy.map((d) => (
              <tr key={d.id}>
                <th>
                  <button
                    aria-pressed={s.selectedEnergyId === d.id}
                    onClick={() => setStudio({ selectedEnergyId: d.id })}
                  >
                    {d.equipment}
                  </button>
                </th>
                <td>{d.kind}</td>
                <td>{d.value}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p>No energy streams.</p>
      )}
    </article>
  );
}
