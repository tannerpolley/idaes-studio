import { NumberField } from "./RangeFields";
import type {
  BipRecord,
  BipRow,
  MethodId,
  SourceInfo,
} from "../../api/databank";
import { sourceLabel } from "./labels";
const headers = {
  kij: "kᵢⱼ",
  alpha: "αᵢⱼ",
  a_ij: "aᵢⱼ",
  a_ji: "aⱼᵢ",
  b_ij: "bᵢⱼ (K)",
  b_ji: "bⱼᵢ (K)",
};
type Field = keyof typeof headers;
export function InteractionTable({
  method,
  nameOf,
  rows,
  overrides,
  sources,
  onChange,
}: {
  method?: MethodId;
  nameOf: (id: string) => string;
  rows: BipRow[];
  overrides: BipRecord[];
  sources: SourceInfo[];
  onChange: (records: BipRecord[]) => void;
}) {
  if (!rows.length) return null;
  const fields = (Object.keys(headers) as Field[]).filter((k) =>
    rows.some((r) => r.cells[k]),
  );
  return (
    <>
      <h3>Binary interactions</h3>
      <div className="db-scroll">
        <table>
          <thead>
            <tr>
              <th>Pair</th>
              {fields.map((k) => (
                <th key={k}>{headers[k]}</th>
              ))}
              <th>Source</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(({ pair, cells, source }) => {
              const name = pair.map(nameOf).join(" / ");
              const record = overrides.find(
                (r) => r.pair[0] === pair[0] && r.pair[1] === pair[1],
              );
              function edit(field: Field, value?: number) {
                const next: BipRecord = { ...record, pair };
                if (value === undefined) delete next[field];
                else next[field] = value;
                const rest = overrides.filter((r) => r !== record);
                onChange(Object.keys(next).length > 1 ? [...rest, next] : rest);
              }
              const hasEdited = fields.some((k) => record?.[k] !== undefined);
              const hasUneditedDatabank = fields.some(
                (k) =>
                  cells[k] &&
                  record?.[k] === undefined &&
                  cells[k].origin === "databank",
              );
              const rowSource = hasEdited
                ? hasUneditedDatabank && source
                  ? `${sourceLabel(source, sources)} · Entered by user`
                  : "Entered by user"
                : sourceLabel(source, sources);
              return (
                <tr key={pair.join(":")}>
                  <th>{name}</th>
                  {fields.map((k) => {
                    const cell = cells[k];
                    if (!cell) return <td key={k}>—</td>;
                    const edited = record?.[k] !== undefined;
                    return (
                      <td
                        key={k}
                        data-origin={edited ? "override" : cell.origin}
                      >
                        <NumberField
                          label={name + " " + headers[k]}
                          value={record?.[k] ?? cell.value}
                          onChange={(value) => edit(k, value)}
                        />
                        {edited ? (
                          <>
                            <span className="db-tag">Edited</span>
                            <button onClick={() => edit(k)}>Reset</button>
                          </>
                        ) : (
                          cell.origin === "default" && (
                            <small>
                              {method === "epc_saft"
                                ? "No sourced value, using 0"
                                : "Not in databank — treated as ideal"}
                            </small>
                          )
                        )}
                      </td>
                    );
                  })}
                  <td>{rowSource}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </>
  );
}
