import type {
  MethodId,
  MethodInfo,
  ValidationResult,
} from "../../api/databank";
import { methods } from "./labels";
export function MethodSelector({
  options,
  checks,
  value,
  onChange,
}: {
  options: MethodInfo[];
  checks?: ValidationResult["methods"];
  value: MethodId;
  onChange: (id: MethodId) => void;
}) {
  return (
    <div className="db-methods">
      {options.map((m) => {
        const check = checks?.find((c) => c.id === m.id);
        const id = m.id as MethodId;
        const enabled = m.available && m.selectable && id in methods;
        return (
          <label key={id}>
            <input
              type="radio"
              name="method"
              checked={id === value}
              disabled={!enabled}
              onChange={() => onChange(id)}
            />
            <span>
              <strong>{methods[id] ?? m.label}</strong>
              <small>
                {m.available ? "Available" : "Not installed"}
                {enabled && check?.applicable
                  ? " · Fits selection"
                  : (check?.reason ?? m.reason) && m.available
                    ? " · " + (check?.reason ?? m.reason)
                    : ""}
              </small>
            </span>
          </label>
        );
      })}
    </div>
  );
}
