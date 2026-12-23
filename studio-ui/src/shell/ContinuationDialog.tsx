import { useEffect, useRef, useState } from "react";
import { continuationSolve } from "../state/commands";
import { isLocked, useStudioStore } from "../state/studioStore";
import {
  isKeySpec,
  qualified,
  unitName,
} from "../utils/engineeringFormat";
import { activeProcessSpecs, isPackageVariable } from "../utils/specs";
import { runAction } from "./MenuBar";

export function ContinuationDialog({ onClose }: { onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current!;
    if (element.showModal) element.showModal();
    else element.open = true;
    return () => element.close?.();
  }, []);
  const state = useStudioStore();
  const { projection, manifest } = state;
  const visible = activeProcessSpecs(projection, manifest);
  const fixed =
    projection?.variables?.filter(
      (v) => v.fixed && !isPackageVariable(v.name, manifest, projection),
    ) ?? [];
  const variables = (visible.length ? visible : fixed).sort(
    (a, b) => Number(isKeySpec(b.name)) - Number(isKeySpec(a.name)),
  );
  const [name, select] = useState(variables[0]?.name ?? "");
  const variable = variables.find((v) => v.name === name);
  const unit = unitName(variable?.units);
  const [target, setTarget] = useState("");
  const [step, setStep] = useState("0.1");
  const stepInit = Number(step || "0.1");
  const valid =
    variable &&
    target !== "" &&
    Number.isFinite(Number(target)) &&
    stepInit > 0 &&
    stepInit <= 1 &&
    !isLocked(state);
  return (
    <dialog
      ref={dialog}
      role="dialog"
      aria-modal="true"
      aria-label="Continuation Solve"
      className="desktop-dialog continuation"
      onCancel={onClose}
      onKeyDown={(e) => {
        if (e.key === "Escape") onClose();
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (!valid) return;
          runAction(() =>
            continuationSolve({
              variable: name,
              target: Number(target),
              stepInit,
            }),
          );
          onClose();
        }}
      >
        <h3>Continuation Solve</h3>
        {variables.length === 0 ? (
          <p>No specified variables are available.</p>
        ) : (
          <>
            <label>
              Specified Variable
              <select
                value={name}
                onChange={(e) => {
                  select(e.target.value);
                  setTarget("");
                }}
              >
                {variables.map((v) => (
                  <option key={v.name} value={v.name}>
                    {qualified(v.name)}
                  </option>
                ))}
              </select>
            </label>
            <p>
              Current Value{" "}
              <output>
                {variable?.value ?? "—"}
                {unit && unit !== "—" ? ` ${unit}` : null}
              </output>
            </p>
            <label>
              Target Value
              <input
                type="number"
                required
                step="any"
                value={target}
                onChange={(e) => setTarget(e.target.value)}
              />
            </label>
            <label>
              Initial Step Size
              <input
                type="number"
                min="0"
                max="1"
                step="any"
                placeholder="0.1"
                value={step}
                onChange={(e) => setStep(e.target.value)}
              />
            </label>
            <small>Use a step greater than 0 and up to 1.</small>
          </>
        )}
        <div>
          <button disabled={!valid}>Run Continuation</button>
          <button type="button" onClick={onClose}>
            Cancel
          </button>
        </div>
      </form>
    </dialog>
  );
}
