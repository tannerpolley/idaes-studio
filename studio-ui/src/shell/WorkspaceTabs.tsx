import { PanelRight } from "lucide-react";
import {
  centerTabs,
  setInspectorOpen,
  setStudio,
  useStudioStore,
  type StudioState,
} from "../state/studioStore";
import { isFullWidth } from "./chrome";
import { StatusStrip } from "./StatusStrip";

export type View = { tab: StudioState["activeCenterTab"]; title: string };
/** Dynamics needs a simulation model, but stays listed while it is open. */
export function workspaceViews(s: StudioState): View[] {
  return [
    ...centerTabs
      .filter(
        (name) =>
          name !== "Dynamics" ||
          s.projection?.mode === "simulate" ||
          s.activeCenterTab === "Dynamics",
      )
      .map((name) => ({ tab: name, title: name })),
    { tab: "economics", title: "Economics & TEA" },
  ];
}

export function WorkspaceTabs() {
  const s = useStudioStore();
  const fullWidth = isFullWidth(s);
  return (
    <div className="worktabs">
      <nav role="tablist" aria-label="Workspace">
        {workspaceViews(s).map(({ tab, title }) => (
          <button
            key={tab}
            role="tab"
            aria-selected={tab === s.activeCenterTab}
            onClick={() => setStudio({ activeCenterTab: tab })}
          >
            {title}
          </button>
        ))}
      </nav>
      <StatusStrip />
      <button
        aria-label="Toggle inspector"
        title={
          fullWidth
            ? "This view uses the full width"
            : s.inspectorOpen
              ? "Hide inspector"
              : "Show inspector"
        }
        aria-pressed={s.inspectorOpen && !fullWidth}
        disabled={fullWidth}
        onClick={() => setInspectorOpen(!s.inspectorOpen)}
      >
        <PanelRight />
      </button>
    </div>
  );
}
