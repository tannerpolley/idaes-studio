import {
  Check,
  History,
  LoaderCircle,
  Pencil,
  TriangleAlert,
  type LucideIcon,
} from "lucide-react";
import * as commands from "../state/commands";
import {
  isEmptyFlowsheet,
  isLocked,
  isStale,
  setStudio,
  useStudioStore,
  type StudioState,
} from "../state/studioStore";
import { failureHeadline, solveSummary, stageLabel } from "../utils/solve";
import { runAction } from "./MenuBar";

type Strip = {
  tone: "busy" | "danger" | "stale" | "draft" | "ok";
  Icon: LucideIcon;
  text: string;
  hint?: string;
  action?: () => unknown;
  disabled?: boolean;
};

function running(s: StudioState) {
  const row = s.iterations.at(-1);
  const verb = s.activeJobKind === "initialize" ? "Initializing" : "Solving";
  if (!row) return stageLabel(s.activeJob!.stage);
  return [
    verb,
    `iteration ${row.iter}`,
    ...(Number.isFinite(row.inf_pr)
      ? [`error ${row.inf_pr === 0 ? "0" : row.inf_pr.toExponential(0)}`]
      : []),
  ].join(" · ");
}

/** The highest-priority solve state, or null when there is nothing to report. */
function current(s: StudioState): Strip | null {
  if (s.pendingAction)
    return { tone: "busy", Icon: LoaderCircle, text: s.pendingAction };
  if (s.activeJob)
    return {
      tone: "busy",
      Icon: LoaderCircle,
      text: running(s),
      hint: "Open solver progress",
      action: () =>
        setStudio({ bottomDrawerOpen: true, activeBottomTab: "Solver" }),
    };
  const last = s.lastSolve;
  const failed = last?.status === "failed" || last?.status === "infeasible";
  if (failed && s.rev <= last.rev)
    return {
      tone: "danger",
      Icon: TriangleAlert,
      text: failureHeadline(last),
      hint: "Open Diagnostics",
      action: () => commands.openResults("Diagnostics"),
    };
  // An edit or restored snapshot after a failed solve also needs a new solve.
  if (failed || isStale(s))
    return {
      tone: "stale",
      Icon: History,
      text: "Results out of date: edited since last solve",
      hint: "Run to update results",
      action: () => runAction(commands.solve),
      disabled: isLocked(s) || isEmptyFlowsheet(s.projection),
    };
  const drafts = Object.keys(s.specDrafts).length;
  if (drafts)
    return {
      tone: "draft",
      Icon: Pencil,
      text: `${drafts} uncommitted edit${drafts === 1 ? "" : "s"}`,
      hint: "Open Calculation Parameters",
      action: () =>
        setStudio({
          activeCenterTab: "Flowsheet",
          inspectorOpen: true,
          activeRightTab: "Calculation Parameters",
        }),
    };
  if (last?.status === "converged")
    return {
      tone: "ok",
      Icon: Check,
      text: solveSummary(last),
      hint: "Open Summary Report",
      action: () => commands.openResults("Summary Report"),
    };
  // Only a cancelled or timed-out run is left.
  if (last && s.rev <= last.rev)
    return {
      tone: "stale",
      Icon: History,
      text: `${last.status === "timeout" ? "Timed out" : "Stopped"}: earlier values were restored`,
      hint: "Open solver progress",
      action: () =>
        setStudio({ bottomDrawerOpen: true, activeBottomTab: "Solver" }),
    };
  return null;
}

export function StatusStrip() {
  const s = useStudioStore();
  const strip = current(s);
  const body = strip && (
    <>
      <strip.Icon className={strip.tone === "busy" ? "spin" : undefined} />
      <span>{strip.text}</span>
    </>
  );
  return (
    // Iterations change several times a second, so only announce settled states.
    <div className="status-strip" aria-live={s.activeJob ? "off" : "polite"}>
      {strip &&
        (strip.action ? (
          <button
            className={strip.tone}
            title={`${strip.text}. ${strip.hint}`}
            disabled={strip.disabled}
            onClick={strip.action}
          >
            {body}
          </button>
        ) : (
          <span className={strip.tone} title={strip.text}>
            {body}
          </span>
        ))}
    </div>
  );
}
