import { useState, useEffect, useRef, type FormEvent } from "react";
import {
  calculateDistillationFug,
  type FugEstimate,
  type FugInput,
  type Profile,
} from "../../api/distillation";
import { Products, chemical, describe, fmt } from "./Display";

export function Shortcut({
  profile,
  locked,
  warm,
}: {
  profile: Profile;
  locked: boolean;
  warm: (input: FugInput) => void;
}) {
  const { column, rev, state_seq, summary } = profile;
  const [mode, setMode] = useState("recovery"),
    [estimate, setEstimate] = useState<FugEstimate>(),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const request = useRef<AbortController | null>(null);
  const { components } = column;
  const [keys, setKeys] = useState(() => components.slice(0, 2));
  useEffect(() => {
    request.current?.abort();
    setBusy(false);
    setEstimate(undefined);
    setError("");
    setKeys(([light, heavy]) => {
      if (!components.includes(light))
        light = components.find((c) => c !== heavy) ?? components[0];
      if (!components.includes(heavy))
        heavy = components.find((c) => c !== light) ?? components[1];
      return [light, heavy];
    });
    return () => request.current?.abort();
  }, [components, rev, state_seq]);
  if (!column.fug_available)
    return (
      <p>
        {column.fug_unavailable_reason
          ? describe(column.fug_unavailable_reason)
          : "Shortcut estimation is unavailable for this column."}
      </p>
    );
  async function run(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const light = Number(data.get("light")),
      heavy = Number(data.get("heavy"));
    const input: FugInput = {
      expected_rev: rev,
      expected_state_seq: state_seq,
      light_key: String(data.get("light_key")),
      heavy_key: String(data.get("heavy_key")),
      reflux_ratio: Number(data.get("reflux")),
      q: data.get("q") ? Number(data.get("q")) : null,
      targets:
        mode === "recovery"
          ? {
              kind: "recovery",
              light_to_distillate: light,
              heavy_to_bottoms: heavy,
            }
          : { kind: "purity", distillate_light: light, bottoms_heavy: heavy },
    };
    setError("");
    if (input.light_key === input.heavy_key) {
      setError("Choose two different components.");
      return;
    }
    if (!(
      light > 0 &&
      light < 1 &&
      heavy > 0 &&
      heavy < 1 &&
      input.reflux_ratio > 0
    )) {
      setError(
        "Enter fractions between zero and one and a positive reflux ratio.",
      );
      return;
    }
    if (
      (event.nativeEvent as SubmitEvent).submitter?.getAttribute("value") ===
      "solve"
    ) {
      if (!locked) warm(input);
      return;
    }
    const controller = (request.current = new AbortController());
    setBusy(true);
    try {
      const out = await calculateDistillationFug(
        column.unit_id,
        input,
        controller.signal,
      );
      if (controller.signal.aborted) return;
      if (
        out.rev !== rev ||
        out.state_seq !== state_seq ||
        out.unit_id !== column.unit_id
      )
        throw new Error("Model changed. Calculate the estimate again.");
      setEstimate(out);
    } catch (e) {
      if (!controller.signal.aborted) setError(describe((e as Error).message));
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  return (
    <>
      <form
        onSubmit={run}
        onChange={() => {
          setEstimate(undefined);
          setError("");
        }}
      >
        <fieldset disabled={busy}>
          {["Light", "Heavy"].map((key, i) => (
            <label key={key}>
              {key} key
              <select
                name={key.toLowerCase() + "_key"}
                value={keys[i] ?? ""}
                onChange={(e) =>
                  setKeys(
                    keys.map((k, index) => (index === i ? e.target.value : k)),
                  )
                }
              >
                {column.components.map((c) => (
                  <option key={c} value={c}>
                    {chemical(c)}
                  </option>
                ))}
              </select>
            </label>
          ))}
          <label>
            Target mode
            <select value={mode} onChange={(e) => setMode(e.target.value)}>
              <option value="recovery">Recovery</option>
              <option value="purity">Purity</option>
            </select>
          </label>
          <label>
            Distillate light {mode}
            <input
              name="light"
              required
              type="number"
              step="any"
              min="0"
              max="1"
              defaultValue="0.9"
            />
          </label>
          <label>
            Bottoms heavy {mode}
            <input
              name="heavy"
              required
              type="number"
              step="any"
              min="0"
              max="1"
              defaultValue="0.9"
            />
          </label>
          <label>
            Reflux ratio
            <input
              name="reflux"
              required
              type="number"
              step="any"
              min="0"
              defaultValue={summary?.reflux_ratio}
            />
          </label>
          <label>
            Feed quality (q)
            <input name="q" type="number" step="any" placeholder="From flash" />
          </label>
          <div className="column-controls">
            <button type="submit">
              {busy ? "Calculating…" : "Calculate Estimate"}
            </button>
            <button type="submit" value="solve" disabled={locked}>
              Warm Start &amp; Solve
            </button>
          </div>
        </fieldset>
      </form>
      {error && <p role="alert">{error}</p>}
      {estimate && (
        <>
          <h4>Shortcut estimate</h4>
          <dl>
            <div>
              <dt>Minimum reflux</dt>
              <dd>{fmt(estimate.r_min)}</dd>
            </div>
            <div>
              <dt>Minimum stages</dt>
              <dd>{fmt(estimate.n_min)}</dd>
            </div>
            <div>
              <dt>Equilibrium stages</dt>
              <dd>{fmt(estimate.n_equilibrium)}</dd>
            </div>
            <div>
              <dt>Recommended trays</dt>
              <dd>{estimate.recommended_trays}</dd>
            </div>
            <div>
              <dt>Recommended feed tray</dt>
              <dd>{estimate.recommended_feed_tray}</dd>
            </div>
            <div>
              <dt>Feed quality ({estimate.q_source})</dt>
              <dd>{fmt(estimate.q)}</dd>
            </div>
            <div>
              <dt>Equilibrium temperature</dt>
              <dd>{fmt(estimate.equilibrium_temperature_K)} K</dd>
            </div>
            <div>
              <dt>Equilibrium pressure</dt>
              <dd>{fmt(estimate.equilibrium_pressure_Pa)} Pa</dd>
            </div>
          </dl>
          <Products {...estimate} />
          {estimate.warnings.map((w, i) => (
            <p key={i}>{describe(w)}</p>
          ))}
        </>
      )}
    </>
  );
}
