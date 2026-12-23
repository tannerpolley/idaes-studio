import { useEffect, useMemo, useState } from "react";
import {
  getCompound,
  getInfo,
  listPackages,
  type DatabankPackagesResponse,
  type MethodInfo,
  type PackageSpec,
  type SourceInfo,
} from "../../api/databank";
import { EngineVerification } from "../databank/EngineVerification";
import { PackageEditor, type ExistingPackage } from "../databank/PackageEditor";
import { equationLabel, states } from "../databank/labels";
import type { PropertyPackageInfo, ReactionInfo } from "../../api/contracts";
import { useStudioStore } from "../../state/studioStore";
import {
  componentLabel,
  formatUnitName,
  label,
  packageLabel,
} from "../../utils/engineeringFormat";
import "../databank/databank.css";
import "./workspace.css";

function equation(reaction: ReactionInfo) {
  const terms = Object.entries(reaction.stoichiometry ?? {});
  function side(sign: number) {
    return terms
      .filter(([, n]) => sign * n > 0)
      .map(
        ([key, n]) =>
          (Math.abs(n) === 1 ? "" : Math.abs(n) + " ") +
          componentLabel(key.split(":").at(-1)!),
      )
      .join(" + ");
  }
  return side(-1) && side(1)
    ? side(-1) + (reaction.kind === "equilibrium" ? " ⇌ " : " → ") + side(1)
    : "—";
}

export default function CompoundsView() {
  const rev = useStudioStore((s) => s.rev);
  const manifest = useStudioStore((s) => s.manifest);
  const [managedState, setManagedState] = useState<
    | { forRev: number; status: "loaded"; data: DatabankPackagesResponse }
    | { forRev: number; status: "error" }
  >();
  const [epcSaftMethod, setEpcSaftMethod] = useState<MethodInfo>();
  const [sources, setSources] = useState<SourceInfo[]>([]);
  const [names, setNames] = useState(new Map<string, string>());
  const [editor, setEditor] = useState<ExistingPackage | null>();
  useEffect(() => {
    const c = new AbortController();
    listPackages(c.signal)
      .then((data) => {
        if (!c.signal.aborted)
          setManagedState({ forRev: rev, status: "loaded", data });
      })
      .catch(() => {
        if (!c.signal.aborted)
          setManagedState({ forRev: rev, status: "error" });
      });
    return () => c.abort();
  }, [rev, editor]);

  const managedStatus =
    managedState?.forRev === rev ? managedState.status : "loading";
  const editable = useMemo(
    () =>
      managedState?.forRev === rev && managedState.status === "loaded"
        ? managedState.data.packages
        : [],
    [managedState, rev],
  );
  const packages = manifest?.property_packages ?? [];
  const hasEpcSaft =
    packages.some((p) => p.provenance != null) ||
    editable.some((item) => item.spec.method === "epc_saft");

  useEffect(() => {
    const c = new AbortController();
    const ids = new Set<string>();
    const fluids = new Set<string>();
    for (const { spec } of editable) {
      const target = spec.method === "helmholtz" ? fluids : ids;
      for (const id of spec.components) target.add(id);
    }
    const remember = ({ id, name }: { id: string; name: string }) => {
      if (!c.signal.aborted) setNames((prev) => new Map(prev).set(id, name));
    };
    if (fluids.size || hasEpcSaft) {
      getInfo(c.signal)
        .then((info) => {
          if (c.signal.aborted) return;
          info.helmholtz_fluids
            .filter((f) => fluids.has(f.id))
            .forEach(remember);
          setEpcSaftMethod(info.methods.find((m) => m.id === "epc_saft"));
          setSources(info.sources ?? []);
        })
        .catch(() => {
          if (!c.signal.aborted) {
            setEpcSaftMethod(undefined);
            setSources([]);
          }
        });
    } else {
      setEpcSaftMethod(undefined);
      setSources([]);
    }
    for (const id of ids) {
      getCompound(id, c.signal)
        .then(remember)
        .catch(() => {});
    }
    return () => c.abort();
  }, [editable, rev, hasEpcSaft]);

  const epcSaftSpecs = useMemo(
    () =>
      new Map<string, PackageSpec>(
        editable.map((item) => [item.name, item.spec]),
      ),
    [editable],
  );
  const nameOf = (id: string) => names.get(id) ?? componentLabel(id);

  const displayEquation = (pkg: PropertyPackageInfo, code?: string | null) => {
    const method = editable.find((item) => item.name === pkg.name)?.spec.method;
    if (
      code === "other" &&
      (method === "nrtl" || method === "uniquac" || method === "epc_saft")
    )
      return equationLabel(method);
    if (code === "other" && pkg.provenance) return equationLabel("epc_saft");
    return code ? equationLabel(code) : "—";
  };

  const reactions = manifest?.reaction_packages ?? [];
  const equipment = (unitNames?: string[]) =>
    unitNames
      ?.map((n) =>
        formatUnitName(n, manifest?.units?.find((u) => u.name === n)?.type_id),
      )
      .join(", ") || "—";

  const compounds = [...new Set(packages.flatMap((p) => p.components))];
  const epcSaftPackages = packages.filter(
    (p) =>
      p.provenance != null ||
      editable.some(
        (item) => item.name === p.name && item.spec.method === "epc_saft",
      ),
  );

  return (
    <article className="engineering-sheet">
      <header>
        <h2>Property Packages</h2>
        <button disabled={editor !== undefined} onClick={() => setEditor(null)}>
          New property package
        </button>
      </header>
      {editor !== undefined && (
        <PackageEditor
          existing={editor ?? undefined}
          onClose={() => setEditor(undefined)}
        />
      )}
      {!packages.length ? (
        <p>No property packages available.</p>
      ) : (
        <>
          <div className="db-scroll">
            <table aria-label="Property packages">
              <thead>
                <tr>
                  <th>Package</th>
                  <th>Equation of state</th>
                  <th>State basis</th>
                  <th>Assigned equipment</th>
                </tr>
              </thead>
              <tbody>
                {packages.map((p) => (
                  <tr key={p.name}>
                    <th>
                      <span className="db-pkg-cell">
                        <span>{packageLabel(p.name)}</span>
                        {editable
                          .filter((item) => item.name === p.name)
                          .map((item) => (
                            <button
                              key={item.name}
                              disabled={editor !== undefined}
                              onClick={() =>
                                setEditor({ ...item, type_id: p.type_id })
                              }
                            >
                              Edit
                            </button>
                          ))}
                      </span>
                    </th>
                    <td>
                      {[
                        ...new Set(
                          p.phases.flatMap((ph) =>
                            ph.eos ? [displayEquation(p, ph.eos)] : [],
                          ),
                        ),
                      ].join(", ") || "—"}
                    </td>
                    <td>
                      {p.state_definition
                        ? (states[p.state_definition] ??
                          label(p.state_definition))
                        : "—"}
                    </td>
                    <td>{equipment(p.used_by)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <EngineVerification
            packages={epcSaftPackages}
            epcSaftMethod={epcSaftMethod}
            specs={epcSaftSpecs}
            specsStatus={managedStatus}
            sources={sources}
            nameOf={nameOf}
          />
          <h3>Compounds</h3>
          <div className="db-scroll">
            <table className="db-compact-table" aria-label="Compounds">
              <thead>
                <tr>
                  <th>Species</th>
                  <th>Property packages</th>
                </tr>
              </thead>
              <tbody>
                {compounds.map((c) => (
                  <tr key={c}>
                    <th>{names.get(c) ?? componentLabel(c)}</th>
                    <td>
                      {packages
                        .filter((p) => p.components.includes(c))
                        .map((p) => packageLabel(p.name))
                        .join(", ")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <h3>Phases</h3>
          <div className="db-scroll">
            <table className="db-compact-table" aria-label="Phases">
              <thead>
                <tr>
                  <th>Phase</th>
                  <th>Package</th>
                  <th>Equation of state</th>
                </tr>
              </thead>
              <tbody>
                {packages.flatMap((p) =>
                  p.phases.map((ph) => (
                    <tr key={p.name + ":" + ph.name}>
                      <th>{label(ph.kind === "other" ? ph.name : ph.kind)}</th>
                      <td>{packageLabel(p.name)}</td>
                      <td>{displayEquation(p, ph.eos)}</td>
                    </tr>
                  )),
                )}
              </tbody>
            </table>
          </div>
        </>
      )}
      <h3>Reaction Packages</h3>
      {reactions.length ? (
        <div className="db-scroll">
          <table aria-label="Reaction packages">
            <thead>
              <tr>
                <th>Package</th>
                <th>Reaction</th>
                <th>Assigned equipment</th>
              </tr>
            </thead>
            <tbody>
              {reactions.map((r) => (
                <tr key={r.name}>
                  <th>{packageLabel(r.name)}</th>
                  <td>
                    {r.reactions?.length
                      ? r.reactions.map((rx) => (
                          <div key={rx.name}>{equation(rx)}</div>
                        ))
                      : "—"}
                  </td>
                  <td>{equipment(r.used_by)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p>No reaction packages assigned.</p>
      )}
    </article>
  );
}
