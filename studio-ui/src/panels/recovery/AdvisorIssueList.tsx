import type {
  AdvisorIssue,
  AdvisorReport,
  RemediationAction,
} from "../../api/recovery";
import { setStudio, useStudioStore } from "../../state/studioStore";
import { qualified } from "../../utils/engineeringFormat";
import { focusUnit } from "./focus";
import { plain, severities } from "./labels";
import { RemediationControl, type ActionProps } from "./RemediationControl";

const rank = { critical: 0, warning: 1, info: 2 };
export function AdvisorIssueList({
  advice,
  ...controls
}: ActionProps & { advice: AdvisorReport }) {
  const selected = useStudioStore((s) => s.selectedUnitId);
  const groups = new Map<string, AdvisorIssue[]>();
  for (const issue of [...advice.issues].sort(
    (a, b) => rank[a.severity] - rank[b.severity],
  )) {
    const key = issue.equipment_label;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(issue);
  }
  function actions(items: RemediationAction[]) {
    return items.map((action) => (
      <RemediationControl
        key={action.action_id}
        action={action}
        {...controls}
      />
    ));
  }
  return (
    <div className="rc-issues">
      <strong>{plain(advice.summary)}</strong>
      {advice.checks_failed.length > 0 && (
        <p>Checks that failed: {advice.checks_failed.map(plain).join(", ")}</p>
      )}
      {Array.from(groups, ([label, issues]) => {
        const { unit_id, arc_id } = issues[0];
        return (
          <section key={label}>
            {arc_id || unit_id ? (
              <button
                onClick={() =>
                  arc_id
                    ? setStudio({ selectedArcId: arc_id, selectedUnitId: null })
                    : focusUnit(unit_id!)
                }
              >
                {plain(label)}
              </button>
            ) : (
              <strong>{plain(label)}</strong>
            )}
            {issues.map((issue) => (
              <article
                key={issue.issue_id}
                className={"rc-card rc-" + issue.severity}
                aria-current={
                  issue.unit_id && issue.unit_id === selected
                    ? "true"
                    : undefined
                }
              >
                <strong>
                  {severities[issue.severity]} · {plain(issue.title)}
                </strong>
                <p>{plain(issue.explanation)}</p>
                {issue.evidence.map((metric, i) => (
                  <div key={i}>
                    {plain(metric.label)}: {plain(metric.display)}
                    {metric.threshold !== null &&
                      " (" + plain(metric.threshold) + ")"}
                  </div>
                ))}
                {issue.refs.length > 0 && (
                  <details>
                    <summary>Technical details</summary>
                    {issue.refs.map((ref) => (
                      <div key={ref.name}>{qualified(ref.name)}</div>
                    ))}
                  </details>
                )}
                {actions(issue.actions)}
              </article>
            ))}
          </section>
        );
      })}
      {actions(advice.flowsheet_actions)}
    </div>
  );
}
