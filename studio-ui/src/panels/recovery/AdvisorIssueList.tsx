import type {
  AdvisorIssue,
  AdvisorReport,
  RemediationAction,
} from "../../api/recovery";
import { focusStream, focusUnit, openRef } from "../../state/navigation";
import { useStudioStore } from "../../state/studioStore";
import {
  formatStreamName,
  formatUnitName,
  qualified,
} from "../../utils/engineeringFormat";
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
      {Array.from(groups, ([groupLabel, issues]) => {
        const { unit_id, arc_id } = issues[0];
        const heading =
          (arc_id && groupLabel === arc_id
            ? formatStreamName(arc_id)
            : plain(groupLabel)) ||
          (arc_id
            ? formatStreamName(arc_id)
            : unit_id
              ? formatUnitName(unit_id)
              : "Flowsheet");
        return (
          <section key={groupLabel}>
            {arc_id || unit_id ? (
              <button
                type="button"
                onClick={() =>
                  arc_id ? focusStream(arc_id) : focusUnit(unit_id!)
                }
              >
                {heading}
              </button>
            ) : (
              <strong>{heading}</strong>
            )}
            {issues.map((issue) => {
              const relatedUnits = issue.related_unit_ids.filter(
                (id) => id && id !== issue.unit_id,
              );
              return (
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
                  {(relatedUnits.length > 0 || issue.refs.length > 0) && (
                    <div className="rc-refs">
                      {relatedUnits.map((uid) => (
                        <button
                          key={uid}
                          type="button"
                          className="rc-ref"
                          onClick={() => focusUnit(uid)}
                        >
                          {formatUnitName(uid)}
                        </button>
                      ))}
                      {issue.refs.map((ref) => (
                        <button
                          key={`${ref.kind}:${ref.name}`}
                          type="button"
                          className="rc-ref"
                          onClick={() => openRef(ref)}
                        >
                          {qualified(ref.name)}
                        </button>
                      ))}
                    </div>
                  )}
                  {actions(issue.actions)}
                </article>
              );
            })}
          </section>
        );
      })}
      {actions(advice.flowsheet_actions)}
    </div>
  );
}
