import { componentLabel } from "../../utils/engineeringFormat";
import { useCallback, useEffect, useState } from "react";
import {
  getCompound,
  getInfo,
  validatePackage,
  type DatabankInfo,
  type PackageSpec,
  type ValidationResult,
} from "../../api/databank";
import type { PatchResult } from "../../api/contracts";
import { api } from "../../api/http";
import { patch, setNotice, useStudioStore } from "../../state/studioStore";
import { changeNotice, CompoundChange } from "./CompoundChange";
import { CompoundPicker } from "./CompoundPicker";
import { InteractionTable } from "./InteractionTable";
import { MethodSelector } from "./MethodSelector";
import { RangeFields } from "./RangeFields";
import { ValidationList } from "./ValidationList";
import { phases, states } from "./labels";
import { packageOps } from "./packageOps";
import { readableErrorMessage } from "./serverMessage";
import "./databank.css";

const conflict =
  "The flowsheet changed while you were editing. Reload the package and apply again.";
const checkFailed =
  "Could not check the equipment that uses this package. Change a selection or reopen the editor to try again.";
function editError(e: unknown, fallback: string) {
  if (e instanceof Error && /409|REV_CONFLICT/.test(e.message)) return conflict;
  return readableErrorMessage(e, fallback);
}
export type ExistingPackage = {
  name: string;
  type_id: string;
  spec: PackageSpec;
};
export function PackageEditor({
  existing,
  onClose,
}: {
  existing?: ExistingPackage;
  onClose: () => void;
}) {
  const rev = useStudioStore((s) => s.rev);
  const [openedAt] = useState(rev);
  const [name, setName] = useState(existing?.name ?? "");
  const [draft, setDraft] = useState<PackageSpec>(
    existing?.spec ?? { method: "ideal", components: [] },
  );
  const [info, setInfo] = useState<DatabankInfo | null>();
  const [names, setNames] = useState(new Map<string, string>());
  const remember = useCallback((items: DatabankInfo["helmholtz_fluids"]) => {
    setNames((prev) => {
      const next = new Map(prev);
      for (const item of items) next.set(item.id, item.name);
      return next;
    });
  }, []);
  const nameOf = (id: string) => names.get(id) ?? componentLabel(id);
  const [checked, setChecked] = useState<{
    draft: PackageSpec;
    result: ValidationResult;
  }>();
  const [failed, setFailed] = useState<PackageSpec>();
  const [applying, setApplying] = useState(false),
    [error, setError] = useState("");

  useEffect(() => {
    const c = new AbortController();
    getInfo(c.signal)
      .then((data) => {
        if (c.signal.aborted) return;
        setInfo(data);
        remember(data.helmholtz_fluids);
        for (const id of existing?.spec.components ?? []) {
          if (data.helmholtz_fluids.some((fluid) => fluid.id === id)) continue;
          getCompound(id, c.signal)
            .then((item) => {
              if (!c.signal.aborted) remember([item]);
            })
            .catch(() => {});
        }
      })
      .catch(() => {
        if (!c.signal.aborted) setInfo(null);
      });
    return () => c.abort();
  }, [existing, remember]);
  // An Apply error describes the draft that was sent.
  useEffect(() => setError((e) => (e === conflict ? e : "")), [draft]);
  useEffect(() => {
    if (!draft.components.length) return;
    const c = new AbortController();
    const timer = setTimeout(() => {
      validatePackage(draft, c.signal)
        .then((result) => {
          if (!c.signal.aborted) setChecked({ draft, result });
        })
        .catch(() => {
          if (!c.signal.aborted) setFailed(draft);
        });
    }, 300);
    return () => {
      clearTimeout(timer);
      c.abort();
    };
  }, [draft]);
  const result = checked?.draft === draft ? checked.result : undefined;
  const previous =
    checked?.draft.method === draft.method &&
    checked.draft.components === draft.components
      ? checked.result
      : undefined;
  const method = info?.methods.find((m) => m.id === draft.method);
  const stale = rev !== openedAt && !applying;

  const old = existing?.spec.components;
  const compoundsChanged =
    !!old &&
    (old.length !== draft.components.length ||
      old.some((id) => !draft.components.includes(id)));
  const jobId = useStudioStore((s) => s.activeJob?.job_id);
  const [preview, setPreview] = useState<{
    of: ValidationResult;
    result?: PatchResult;
    error?: string;
  }>();
  useEffect(() => {
    if (!existing || !compoundsChanged || !result?.ok || jobId) return;
    let current = true;
    const show = (outcome: { result?: PatchResult; error?: string }) =>
      current && setPreview({ of: result, ...outcome });
    api
      .patch({
        expected_rev: openedAt,
        ops: packageOps(existing, existing.name, result),
        dry_run: true,
      })
      .then((output) => {
        if (!output.ok)
          throw new Error(output.errors?.[0]?.message ?? "Edit rejected");
        show({ result: output });
      })
      .catch((e) => show({ error: editError(e, checkFailed) }));
    return () => {
      current = false;
    };
  }, [existing, compoundsChanged, result, jobId, openedAt]);
  const change =
    compoundsChanged && preview?.of === result ? preview : undefined;
  async function apply() {
    if (!result?.ok || applying || stale) return;
    setApplying(true);
    setError("");
    try {
      const output = await patch(...packageOps(existing, name.trim(), result));
      const notice = compoundsChanged && changeNotice(output, nameOf);
      if (notice) setNotice({ text: notice });
      onClose();
    } catch (e) {
      setError(
        editError(
          e,
          "Could not apply this package. " +
            (existing
              ? "Check the compounds, phases and the equipment that uses this package."
              : "Check the name and selections."),
        ),
      );
      setApplying(false);
    }
  }
  return (
    <fieldset className="db-editor" disabled={applying}>
      <legend>
        {existing ? "Edit property package" : "New property package"}
      </legend>
      <label>
        Package name
        <input
          value={name}
          readOnly={!!existing}
          onChange={(e) => setName(e.target.value)}
        />
      </label>
      {info ? (
        <>
          <CompoundPicker
            info={info}
            helmholtzOnly={draft.method === "helmholtz"}
            epcSaft={draft.method === "epc_saft"}
            nameOf={nameOf}
            onResults={remember}
            selected={draft.components}
            onChange={(components) => {
              setDraft({
                ...draft,
                components,
                bips: draft.bips?.filter((r) =>
                  r.pair.every((id) => components.includes(id)),
                ),
              });
            }}
          />
          <h3>Property method</h3>
          <MethodSelector
            options={info.methods}
            checks={previous?.methods}
            value={draft.method}
            onChange={(id) => {
              const option = info.methods.find((m) => m.id === id)!;

              setDraft({
                ...draft,
                method: id,
                bips: [],
                state: option.states[0] as PackageSpec["state"],
                phases: option.phases[0],
              });
            }}
          />
          <div className="db-row">
            {method?.phases.length ? (
              <label>
                Phases
                <select
                  value={
                    draft.phases && method.phases.includes(draft.phases)
                      ? draft.phases
                      : method.phases[0]
                  }
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      phases: e.target.value as PackageSpec["phases"],
                    })
                  }
                >
                  {method.phases.map((p) => (
                    <option key={p} value={p}>
                      {phases[p] ?? p}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            {method?.states.length ? (
              <label>
                State basis
                <select
                  value={
                    draft.state && method.states.includes(draft.state)
                      ? draft.state
                      : method.states[0]
                  }
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      state: e.target.value as PackageSpec["state"],
                    })
                  }
                >
                  {method.states.map((s) => (
                    <option key={s} value={s}>
                      {states[s] ?? s}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
          </div>
          {previous?.bounds && (
            <RangeFields
              bounds={previous.bounds}
              overrides={draft.bounds}
              onChange={(bounds) => setDraft({ ...draft, bounds })}
            />
          )}
          <InteractionTable
            method={draft.method}
            nameOf={nameOf}
            rows={previous?.bips ?? []}
            sources={info.sources}
            overrides={draft.bips ?? []}
            onChange={(bips) => setDraft({ ...draft, bips })}
          />
          {!draft.components.length ? (
            <p>Select at least one compound.</p>
          ) : result ? (
            <>
              <ValidationList issues={result.issues} />
              <div aria-live="polite">
                {change?.result ? (
                  <CompoundChange result={change.result} nameOf={nameOf} />
                ) : compoundsChanged && result.ok && !change ? (
                  <p>
                    {jobId
                      ? "Wait for the run to finish."
                      : "Checking the equipment that uses this package…"}
                  </p>
                ) : null}
              </div>
            </>
          ) : (
            <p role="status">
              {failed === draft
                ? "Could not validate this selection."
                : "Checking selection…"}
            </p>
          )}
        </>
      ) : (
        <p>
          {info === null ? "Could not load the databank." : "Loading databank…"}
        </p>
      )}
      {(stale || error || change?.error) && (
        <p role="alert">{stale ? conflict : error || change?.error}</p>
      )}
      <div className="db-actions">
        <button onClick={onClose}>Cancel</button>
        <button
          className="db-primary"
          disabled={
            !info ||
            !name.trim() ||
            !result?.ok ||
            applying ||
            stale ||
            error === conflict ||
            (compoundsChanged && !change?.result)
          }
          onClick={apply}
        >
          {applying ? "Applying…" : "Apply"}
        </button>
      </div>
    </fieldset>
  );
}
