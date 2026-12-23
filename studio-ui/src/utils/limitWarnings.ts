import type {
  DiagnosticsReport,
  VariableInfo,
  WarningItem,
} from "../api/contracts";

export const FIXED_OUT_OF_BOUNDS_CODE = "fixed_out_of_bounds";

export type FixedLimitViolation = {
  value: number;
  side: "below" | "above";
  kind: "lower" | "upper";
  limit: number;
  lower: number | null;
  upper: number | null;
};

export function fixedLimitWarnings(
  diagnostics?: DiagnosticsReport | null,
): WarningItem[] {
  return (diagnostics?.warnings ?? []).filter(
    (w) => w.code === FIXED_OUT_OF_BOUNDS_CODE,
  );
}

export function fixedLimitComponents(
  diagnostics?: DiagnosticsReport | null,
): Set<string> {
  const names = new Set<string>();
  for (const w of fixedLimitWarnings(diagnostics)) {
    for (const c of w.components ?? []) {
      names.add(c);
    }
  }
  return names;
}

export function fixedLimitViolation(
  value: number | null | undefined,
  lb: number | null | undefined,
  ub: number | null | undefined,
  relTol = 1e-12,
): FixedLimitViolation | null {
  if (value == null || !Number.isFinite(value)) return null;
  const lower = lb != null && Number.isFinite(lb) ? lb : null;
  const upper = ub != null && Number.isFinite(ub) ? ub : null;
  let side: "below" | "above";
  let kind: "lower" | "upper";
  let limit: number;
  if (lower !== null && value < lower) {
    side = "below";
    kind = "lower";
    limit = lower;
  } else if (upper !== null && value > upper) {
    side = "above";
    kind = "upper";
    limit = upper;
  } else {
    return null;
  }
  if (
    Math.abs(value - limit) <=
    relTol * Math.max(Math.abs(value), Math.abs(limit))
  ) {
    return null;
  }
  return { value, side, kind, limit, lower, upper };
}

export function hasFixedLimitViolation(v: VariableInfo): boolean {
  return v.fixed && fixedLimitViolation(v.value, v.lb, v.ub) !== null;
}
