import { useState } from "react";
import type { PackageSpec, ValidationResult } from "../../api/databank";
// Preserve intermediate input such as a minus sign while typing a coefficient.
export function NumberField({
  label,
  value,
  onChange,
}: {
  label: string;
  value: number;
  onChange: (n: number) => void;
}) {
  const [text, setText] = useState<string>();
  return (
    <input
      type="number"
      step="any"
      aria-label={label}
      value={text ?? value}
      onBlur={() => setText(undefined)}
      onChange={(e) => {
        setText(
          Number.isFinite(e.target.valueAsNumber) ? undefined : e.target.value,
        );
        if (Number.isFinite(e.target.valueAsNumber))
          onChange(e.target.valueAsNumber);
      }}
    />
  );
}
const quantities = {
  temperature: "Temperature (K)",
  pressure: "Pressure (kPa)",
  flow: "Flow (mol/s)",
};
const points = ["Minimum", "Nominal", "Maximum"];
export function RangeFields({
  bounds,
  overrides,
  onChange,
}: {
  bounds: NonNullable<ValidationResult["bounds"]>;
  overrides: PackageSpec["bounds"];
  onChange: (bounds: PackageSpec["bounds"]) => void;
}) {
  return (
    <>
      <h3>Operating ranges</h3>
      <div className="db-scroll">
        <table>
          <thead>
            <tr>
              <th>Quantity</th>
              {points.map((p) => (
                <th key={p}>{p}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {(Object.keys(quantities) as (keyof typeof quantities)[]).map(
              (k) => {
                const values = overrides?.[k] ?? bounds[k],
                  scale = k === "pressure" ? 1000 : 1;
                return (
                  <tr key={k}>
                    <th>{quantities[k]}</th>
                    {values.map((v, i) => (
                      <td key={i}>
                        <NumberField
                          label={quantities[k] + " " + points[i]}
                          value={v / scale}
                          onChange={(number) => {
                            const next: typeof values = [...values];
                            next[i] = number * scale;
                            onChange({ ...overrides, [k]: next });
                          }}
                        />
                      </td>
                    ))}
                  </tr>
                );
              },
            )}
          </tbody>
        </table>
      </div>
    </>
  );
}
