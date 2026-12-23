import type {
  MethodId,
  MethodInfo,
  ValidationResult,
} from "../../api/databank";
import { methods } from "./labels";

export function methodNextStep(m: MethodInfo): string | null {
  if (m.id !== "epc_saft") return null;
  const reason = m.reason?.trim() ?? "";
  if (/\binstall\b/i.test(reason)) return null;
  if (!m.available) {
    return "Install the ePC-SAFT Engine and epcsaft-pse in Studio's Python environment.";
  }
  if (!m.selectable) {
    if (/epcsaft-pse/i.test(reason) && /missing/i.test(reason)) {
      return "Install epcsaft-pse in Studio's Python environment.";
    }
    return "Check the ePC-SAFT Engine and epcsaft-pse installation in Studio's Python environment.";
  }
  return null;
}

export function methodAvailabilityText(m: MethodInfo, enabled: boolean) {
  if (!m.available) {
    const rawReason = m.reason?.trim() ?? "";
    const stripped = rawReason.replace(/^not installed\.?\s*/i, "").trim();
    const reason = stripped || null;
    const nextStep = methodNextStep(m);
    const detail = [reason, nextStep].filter(Boolean).join(" ") || null;
    return { state: "absent" as const, status: "Not installed", detail };
  }
  if (!enabled) {
    const reason = m.reason?.trim() || null;
    const nextStep = methodNextStep(m);
    const detail = [reason, nextStep].filter(Boolean).join(" ") || null;
    return {
      state: "unusable" as const,
      status: "Installed, not usable",
      detail,
    };
  }
  return { state: "usable" as const, status: "Available", detail: null };
}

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
        const info = methodAvailabilityText(m, enabled);
        const detail = enabled
          ? check?.applicable
            ? "Fits selection"
            : (check?.reason ?? m.reason)
          : info.detail;
        return (
          <label key={id} data-method-state={info.state}>
            <input
              type="radio"
              name="method"
              checked={id === value}
              disabled={!enabled}
              onChange={() => onChange(id)}
            />
            <span className="db-method-body">
              <span className="db-method-head">
                <strong>{methods[id] ?? m.label}</strong>
                <span className="db-tag db-method-status" data-state={info.state}>
                  {info.status}
                </span>
              </span>
              {detail && <small>{detail}</small>}
            </span>
          </label>
        );
      })}
    </div>
  );
}
