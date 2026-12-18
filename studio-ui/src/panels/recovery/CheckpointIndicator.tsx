import { useState } from "react";
import type { EvidenceIndex } from "../../api/recovery";
export function CheckpointIndicator({
  evidence,
  disabled,
  restore,
}: {
  evidence: EvidenceIndex;
  disabled: boolean;
  restore: (name: string) => void;
}) {
  const [selected, select] = useState<string>();
  const count = evidence.stage_checkpoints.length;
  function point(label: string, button: string, name: string) {
    return (
      <div className="rc-line">
        {label}
        {selected === name ? (
          <>
            <span>Replace the current model values?</span>
            <button
              disabled={disabled}
              onClick={() => {
                select(undefined);
                restore(name);
              }}
            >
              Confirm {button.toLowerCase()}
            </button>
            <button onClick={() => select(undefined)}>Cancel</button>
          </>
        ) : (
          <button disabled={disabled} onClick={() => select(name)}>
            {button}
          </button>
        )}
      </div>
    );
  }
  return (
    <div className="rc-checkpoints">
      {point("Starting point saved", "Restore", evidence.pre_snapshot)}
      {evidence.failed_snapshot &&
        point(
          "Failed attempt kept for review",
          "Load failed attempt",
          evidence.failed_snapshot,
        )}
      <small>
        {count} stage checkpoint{count === 1 ? "" : "s"} preserved
      </small>
    </div>
  );
}
