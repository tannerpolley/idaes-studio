import type { ValidationIssue } from "../../api/databank";
export function ValidationList({ issues }: { issues: ValidationIssue[] }) {
  return (
    <div aria-live="polite">
      {Object.entries({
        error: "Errors",
        warning: "Warnings",
        info: "Notes",
      }).map(([severity, title]) => {
        const group = issues.filter((i) => i.severity === severity);
        return group.length ? (
          <section key={severity} data-severity={severity}>
            <h3>{title}</h3>
            <ul>
              {group.map((issue, i) => (
                <li key={i}>{issue.message}</li>
              ))}
            </ul>
          </section>
        ) : null;
      })}
    </div>
  );
}
