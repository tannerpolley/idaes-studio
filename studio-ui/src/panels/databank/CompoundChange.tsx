import type { PatchResult } from "../../api/contracts";
import { componentLabel, qualified } from "../../utils/engineeringFormat";

type NameOf = (id: string) => string;

function paths(result: PatchResult, key: "removed_specs" | "unspecified") {
  const value = result.diff_summary?.[key];
  return Array.isArray(value) ? value.map(String) : [];
}

/** Name a variable with the databank name of its compound. */
function pathLabel(path: string, nameOf: NameOf) {
  const id = path.match(/([^[\],\s'"]+)['"]?\]$/)?.[1] ?? "";
  return qualified(path.startsWith("fs.") ? path : "fs." + path).replace(
    componentLabel(id),
    () => nameOf(id),
  );
}

/** What Apply will remove, and what the user must then specify. */
export function CompoundChange({
  result,
  nameOf,
}: {
  result: PatchResult;
  nameOf: NameOf;
}) {
  const lists = {
    "Apply removes these specifications": paths(result, "removed_specs"),
    "Specify these after Apply": paths(result, "unspecified"),
  };
  return Object.entries(lists).map(([title, items]) =>
    items.length ? (
      <section key={title} data-severity="warning">
        <h3>{title}</h3>
        <ul>
          {items.map((path) => (
            <li key={path}>{pathLabel(path, nameOf)}</li>
          ))}
        </ul>
      </section>
    ) : null,
  );
}

/** The next step after Apply. */
export function changeNotice(result: PatchResult, nameOf: NameOf) {
  const missing = paths(result, "unspecified");
  const text: string[] = [];
  if (missing.length) {
    const names = missing.slice(0, 4).map((path) => pathLabel(path, nameOf));
    if (missing.length > 4) names.push(`${missing.length - 4} more`);
    text.push(`Still to specify: ${names.join(", ")}.`);
  }
  if (result.dof_after)
    text.push(`Degrees of Freedom: ${result.dof_after}. It must be 0 to run.`);
  if (missing.length || paths(result, "removed_specs").length)
    text.push(
      "Other values did not change. Check that the mole fractions of each feed add up to 1.",
    );
  return text.join(" ");
}
