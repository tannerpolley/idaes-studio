import type { Run } from "../../api/dynamics";
import { edit, explain, launch, useDynamics } from "./model";
import { TrialEditor, targetName } from "./TrialEditor";
import { StripCharts } from "./StripCharts";
import "./dynamics.css";

export function DynamicsPanel() {
  const { view, config, names, issue, retry, stale } = useDynamics();
  const { seed, run, pending, trial, snapshot, error } = view;
  const runError = run?.error && explain(run.error);
  const spec = trial ?? config?.dynamic;
  const busy = !!pending || run?.status === "running";
  const incompatible =
    spec &&
    [
      ...spec.holdups,
      ...spec.disturbances.map((d) => d.target),
      ...spec.controllers.flatMap((c) => [c.cv, c.mv]),
    ].some((h) => !config?.units.includes(h.unit));
  return (
    <div className="sp dynamics">
      {issue && (
        <p role="alert">
          {issue} <button onClick={retry}>Retry</button>
        </p>
      )}
      {!config && !issue && <p>Loading project settings…</p>}
      {config && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const action = (
              e.nativeEvent as SubmitEvent
            ).submitter?.getAttribute("value");
            if (!busy && spec && action)
              launch(
                config,
                action === "step" ? "step" : action === "seed" ? "seed" : "run",
              );
          }}
        >
          <div className="dy-row dy-tools">
            <select
              aria-label="Steady state"
              disabled={!!pending}
              value={snapshot ?? ""}
              onChange={(e) => edit({ snapshot: e.target.value })}
            >
              <option value="">Current steady state</option>
              {names.map((n) => (
                <option key={n}>{n}</option>
              ))}
              {snapshot && !names.includes(snapshot) && (
                <option value={snapshot}>Snapshot unavailable</option>
              )}
            </select>
            <button disabled={busy || !spec} value="seed">
              Preview Seed
            </button>
            <button disabled={busy || !spec} className="dy-primary" value="run">
              Run Dynamics
            </button>
            <button
              disabled={busy || !spec?.disturbances.length}
              title="Apply only the first disturbance as a step"
              value="step"
            >
              Step Test
            </button>
            {pending && <span role="status">{pending}…</span>}
          </div>
          {error && <p role="alert">{error}</p>}
          {seed && (
            <div className="dy-row">
              <strong>Seed preview {stale(seed) && "· Stale"}</strong>
              <span>DOF {seed.dof}</span>
              <span>Units {seed.units_ok ? "pass" : "fail"}</span>
              <span>
                Max relative residual{" "}
                {seed.max_relative_residual.toExponential(2)}
              </span>
              {seed.values.map((v, i) => (
                <span key={i}>
                  {targetName(v.target)} · {v.value} {v.units}
                </span>
              ))}
            </div>
          )}
          {(!spec || incompatible || error || run?.error) && (
            <p>
              {!spec
                ? "This project has no dynamics settings. "
                : incompatible
                  ? "The trial references equipment outside this project. "
                  : ""}
              <a
                download="heated-tank.yaml"
                href={
                  "data:text/yaml;charset=utf-8," +
                  encodeURIComponent(config.template_yaml)
                }
              >
                Download template YAML
              </a>
            </p>
          )}
          <fieldset disabled={!!pending} className="dy-editor">
            {spec && (
              <>
                <div className="dy-row">
                  <strong>
                    {trial
                      ? "Temporary trial · project unchanged"
                      : "Project settings"}
                  </strong>
                  <button
                    type="button"
                    disabled={!trial}
                    onClick={() => edit({ trial: undefined })}
                  >
                    Reset to project config
                  </button>
                </div>
                <TrialEditor spec={spec} units={config.units} />
              </>
            )}
          </fieldset>
        </form>
      )}
      <div className="dy-results">
        {run ? (
          <>
            <div className="dy-row">
              <span
                role="status"
                data-check={
                  run.status === "converged"
                    ? "pass"
                    : run.status === "running"
                      ? "pending"
                      : "fail"
                }
              >
                {
                  {
                    running: "Provisional · " + run.stage,
                    converged: "Converged · Final",
                    failed: "Failed · Partial results",
                    timeout: "Timed out · Partial results",
                  }[run.status]
                }
              </span>
              <time>{run.elapsed_s.toFixed(1)} s elapsed</time>
              {stale(run) && <strong>Stale · Project changed</strong>}
              <span>{run.snapshot ?? "Current steady state"}</span>
            </div>
            {runError && runError !== error && <p role="alert">{runError}</p>}
            <Verification run={run} />
            <StripCharts key={run.run_id} run={run} />
          </>
        ) : (
          spec && (
            <>
              <h3>Strip charts</h3>
              <p>
                Preview the steady state or run a trial to see trajectories and
                balance checks.
              </p>
              <p>
                Step Test applies only the first disturbance as a step. Trial
                edits leave the project unchanged.
              </p>
            </>
          )
        )}
      </div>
    </div>
  );
}
function Verification({ run }: { run: Run }) {
  const c = run.checks;
  const dof = c
    ? [c.steady_dof, c.plant_dof, c.controller_dof, c.grid_dof].join(" → ")
    : "";
  const badges: [string, boolean | null | undefined][] = [
    ["DOF " + dof, c && c.steady_dof === 0 && c.grid_dof === 0],
    ["Units", c?.units_ok],
    ["Bounds", c?.bounds_ok],
    [
      "Residuals",
      c?.max_relative_residual == null || c.max_raw_residual == null
        ? null
        : c.residuals_ok,
    ],
    ["Material balance", c?.max_material_mol_s == null ? null : c.material_ok],
    ["Energy balance", c?.max_energy_w == null ? null : c.energy_ok],
  ];
  return (
    <div className="dy-row" aria-label="Verification">
      {badges.map(([name, value]) => {
        const status = value == null ? "pending" : value ? "pass" : "fail";
        return (
          <span
            key={name}
            title={
              name.startsWith("DOF")
                ? "Steady → Plant → Controller → Grid"
                : undefined
            }
            data-check={status}
          >
            {name} · {status}
          </span>
        );
      })}
    </div>
  );
}
