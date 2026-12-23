import { useState } from "react";
import type { RemediationAction } from "../../api/recovery";
import { focusUnit, openRef } from "../../state/navigation";
import { formatUnitName, qualified } from "../../utils/engineeringFormat";
import { plain } from "./labels";

export interface ActionProps {
  disabled: boolean;
  apply: (action: RemediationAction) => void;
}

function fullTarget(target: string): string {
  return /^(?:fs|ECON)\./.test(target) ? target : "fs." + target;
}

export function RemediationControl({
  action,
  disabled,
  apply,
}: ActionProps & { action: RemediationAction }) {
  const [open, setOpen] = useState(false);
  const { params } = action;
  return (
    <div>
      <button
        type="button"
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
          {params.kind === "rescale_unit" ||
          params.kind === "reinitialize_unit" ? (
            <div className="rc-refs">
              <button
                type="button"
                className="rc-ref"
                disabled={disabled}
                onClick={() => focusUnit(params.unit_id)}
              >
                {formatUnitName(params.unit_id)}
              </button>
            </div>
          ) : params.kind === "relax_bound" ? (
            <div className="rc-refs">
              <button
                type="button"
                className="rc-ref"
                disabled={disabled}
                onClick={() =>
                  openRef({
                    kind: "variable",
                    name: fullTarget(params.target),
                  })
                }
              >
                {qualified(params.target)}
              </button>
            </div>
          ) : params.kind === "flip_spec" &&
            (params.unfix_target || params.fix_target) ? (
            <div className="rc-refs">
              {params.unfix_target && (
                <button
                  type="button"
                  className="rc-ref"
                  disabled={disabled}
                  onClick={() =>
                    openRef({
                      kind: "variable",
                      name: fullTarget(params.unfix_target!),
                    })
                  }
                >
                  {qualified(params.unfix_target)}
                </button>
              )}
              {params.fix_target && (
                <button
                  type="button"
                  className="rc-ref"
                  disabled={disabled}
                  onClick={() =>
                    openRef({
                      kind: "variable",
                      name: fullTarget(params.fix_target!),
                    })
                  }
                >
                  {qualified(params.fix_target)}
                </button>
              )}
            </div>
          ) : null}
          <div className="rc-line">
            <button
              type="button"
              disabled={disabled}
              onClick={() => {
                setOpen(false);
                apply(action);
              }}
            >
              Apply
            </button>
            <button type="button" onClick={() => setOpen(false)}>
              Cancel
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
