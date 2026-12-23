import { X } from "lucide-react";
import { runNoticeAction } from "../state/navigation";
import {
  clearNotice,
  isLocked,
  setStudio,
  useStudioStore,
  type NoticeAction,
} from "../state/studioStore";
import { message } from "../utils/engineeringFormat";
import { parseError } from "../utils/errors";

const actionLabels: Record<NoticeAction, string> = {
  diagnostics: "Open Diagnostics",
  thermodynamics: "Open Compounds & Thermodynamics",
  files: "Open Project Files",
  reload: "Reload Workspace",
};

/** One message at the bottom centre of the canvas. Errors outrank notices. */
export function Toast() {
  const s = useStudioStore();
  const isError = !!s.error;
  const text = s.error
    ? // Raw server responses carry braces; everything else is already a sentence.
      /[{}]/.test(s.error)
      ? parseError(s.error).text
      : message(s.error)
    : s.notice?.text;
  if (!text) return null;
  const action = isError ? s.errorAction : s.notice?.action;
  const dismiss = () =>
    isError ? setStudio({ error: null, errorAction: null }) : clearNotice();
  return (
    <div
      className={isError ? "toast danger" : "toast"}
      role={isError ? "alert" : "status"}
    >
      <span>{text}</span>
      {action && (
        <button
          className="toast-action"
          disabled={action === "reload" && isLocked(s)}
          onClick={() => {
            dismiss();
            runNoticeAction(action);
          }}
        >
          {actionLabels[action]}
        </button>
      )}
      <button aria-label="Dismiss" title="Dismiss" onClick={dismiss}>
        <X />
      </button>
    </div>
  );
}
