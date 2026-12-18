import type { FlowsheetOp, JsonValue } from "../../api/contracts";
import type { ValidationResult } from "../../api/databank";
export function packageOps(
  existing: { name: string; type_id: string } | undefined,
  name: string,
  result: ValidationResult,
): [FlowsheetOp, ...FlowsheetOp[]] {
  const config = result.config as unknown as Record<string, JsonValue>;
  const add: FlowsheetOp = {
    op: "add_property_package",
    name,
    type_id: result.type_id,
    config,
  };
  if (!existing) return [add];
  if (existing.type_id === result.type_id && existing.name === name)
    return [{ op: "update_property_package", name, config }];
  return [{ op: "remove_property_package", name: existing.name }, add];
}
