import { useState } from "react";
import type { RemediationAction } from "../../api/recovery";
import { plain } from "./labels";
export interface ActionProps {
  disabled: boolean;
  apply: (action: RemediationAction) => void;
}
export function RemediationControl({
  action,
  disabled,
  apply,
}: ActionProps & { action: RemediationAction }) {
  const [open, setOpen] = useState(false);
  return (
    <div>
      <button
        disabled={disabled}
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        {plain(action.title)}
      </button>
      {open && (
        <div className="rc-confirm">
          <p>A restore point is saved first.</p>
          <p>{plain(action.description)}</p>
          {action.risk === "changes_specs" && (
            <strong>This changes a specification.</strong>
          )}
          <div className="rc-line">
            <button
              disabled={disabled}
              onClick={() => {
                setOpen(false);
                apply(action);
              }}
            >
              Apply
            </button>
            <button onClick={() => setOpen(false)}>Cancel</button>
          </div>
        </div>
      )}
    </div>
  );
}
