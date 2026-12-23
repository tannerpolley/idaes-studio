import { useState } from "react";
import type { PlanAssumption } from "../../api/contracts";
import { useStudioStore } from "../../state/studioStore";
import { convert, message, unitName } from "../../utils/engineeringFormat";
import {
  fromDisplay,
  unitChoices,
  type UnitSystem,
} from "../../utils/unitSystem";
import { planners, useBuild } from "./useBuild";

function Assumption({
  a,
  system,
  value,
  edit,
  busy,
}: {
  a: PlanAssumption;
  system: UnitSystem;
  value: number;
  edit: (key: string, value: number) => void;
  busy: boolean;
}) {
  const choices = unitChoices(a.units, system);
  const [unit, setUnit] = useState(choices[0]);
  // Converting back from model units can turn the first "8" into "7.9999999999999".
  const [typed, setTyped] = useState<string>();
  const label = message(a.label);
  return (
    <div className="build-assumption">
      <strong>{label}</strong>
      <div className="line">
        <input
          type="number"
          step="any"
          aria-label={label}
          disabled={busy}
          value={
            typed ??
            (Number.isFinite(value)
              ? convert(value, unitName(a.units), unit)
              : "")
          }
          onChange={(e) => {
            setTyped(e.currentTarget.value);
            edit(
              a.key,
              fromDisplay(e.currentTarget.valueAsNumber, unit, a.units),
            );
          }}
        />
        <select
          aria-label={label + " units"}
          value={unit}
          disabled={busy}
          onChange={(e) => {
            setTyped(undefined);
            setUnit(e.currentTarget.value);
          }}
        >
          {choices.map((choice) => (
            <option key={choice}>{choice}</option>
          ))}
        </select>
      </div>
      {a.note && (
        <small>
          <strong>Basis</strong> {message(a.note)}
        </small>
      )}
    </div>
  );
}

const prompts = [
  "Add a cooler after the Recycle Compressor",
  "Set the Reactor Preheater outlet temperature to 600 °C",
];
export default function BuildPlanCard() {
  const system = useStudioStore((s) => s.unitSystem);
  const [provider, setProvider] = useState<keyof typeof planners>("auto");
  const [model, setModel] = useState("");
  const [prompt, setPrompt] = useState("");
  const {
    plan,
    values,
    preview,
    busy,
    locked,
    notice,
    error,
    valid,
    lastBuild,
    canBuild,
    createPlan,
    edit,
    discard,
    build,
    undoBuild,
  } = useBuild();
  const dof = preview?.dof_after;
  const custom = provider !== "auto" && provider !== "builtin";
  return (
    <div className="build-workflow">
      {notice && <p role="status">{message(notice)}</p>}
      {error && <div role="alert">{message(error)}</div>}
      {plan ? (
        <section className="build-plan">
          <small>{planners[plan.planner]}</small>
          <h2>{message(plan.summary)}</h2>
          <h3>Proposed Changes</h3>
          <ol>
            {plan.changes?.map((change, i) => (
              <li key={i}>{message(change.description)}</li>
            ))}
          </ol>
          {!!plan.assumptions?.length && (
            <>
              <h3>Engineering Assumptions</h3>
              {plan.assumptions.map((a) => (
                <Assumption
                  key={system + a.key}
                  a={a}
                  system={system}
                  value={values[a.key]}
                  edit={edit}
                  busy={busy}
                />
              ))}
            </>
          )}
          <div className="build-preview" role="status">
            {dof != null && (
              <strong>
                Degrees of Freedom after build: {dof} (
                {dof === 0
                  ? "Ready"
                  : dof > 0
                    ? "Underspecified"
                    : "Overspecified"}
                )
              </strong>
            )}
            {!valid
              ? "Enter a number for every assumption."
              : !preview && !error
                ? "Checking changes…"
                : preview && !preview.ok && !preview.errors?.length
                  ? "The proposed changes could not be applied."
                  : null}
            {preview?.warnings?.map((warning, i) => (
              <p key={i}>{message(warning)}</p>
            ))}
            {preview?.errors?.map((issue, i) => (
              <p key={i}>{message(issue.message)}</p>
            ))}
          </div>
          <div className="line">
            <button
              className="build-primary"
              disabled={!canBuild}
              onClick={build}
            >
              Build
            </button>
            <button disabled={busy} onClick={discard}>
              Discard Plan
            </button>
          </div>
        </section>
      ) : (
        <>
          {lastBuild && (
            <section className="build-plan">
              <strong role="status">Build applied</strong>
              <p>{message(lastBuild.summary)}</p>
              <button disabled={locked || busy} onClick={undoBuild}>
                Undo Build
              </button>
            </section>
          )}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (!busy && prompt.trim())
                void createPlan({
                  message: prompt.trim(),
                  provider,
                  model: custom ? model.trim() || undefined : undefined,
                });
            }}
          >
            <label>
              Planner
              <select
                aria-label="Planner"
                value={provider}
                disabled={busy}
                onChange={(e) =>
                  setProvider(e.target.value as keyof typeof planners)
                }
              >
                {Object.entries(planners).map(([key, label]) => (
                  <option key={key} value={key}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            {custom && (
              <input
                aria-label="Model"
                placeholder="Default model"
                disabled={busy}
                value={model}
                onChange={(e) => setModel(e.target.value)}
              />
            )}
            <label>
              Describe the change
              <textarea
                rows={4}
                aria-label="Describe the change"
                disabled={busy}
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
              />
            </label>
            <button className="build-primary" disabled={busy || !prompt.trim()}>
              Create Plan
            </button>
            <h3>Try an example</h3>
            {prompts.map((text) => (
              <button
                key={text}
                type="button"
                disabled={busy}
                onClick={() => setPrompt(text)}
              >
                {text}
              </button>
            ))}
          </form>
        </>
      )}
    </div>
  );
}
