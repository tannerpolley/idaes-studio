import { useEffect, useState } from "react";
import {
  getCompound,
  getInfo,
  listPackages,
  type DatabankPackagesResponse,
  type MethodInfo,
  type PropertyPackageWithProvenance,
} from "../../api/databank";
import { EngineVerification } from "../databank/EngineVerification";
import { PackageEditor, type ExistingPackage } from "../databank/PackageEditor";
import { defaultTypeId, equationLabel, states } from "../databank/labels";
import type { ReactionInfo } from "../../api/contracts";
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

function unbuiltPhaseKinds(phases?: "VL" | "L" | "V"): ("vapor" | "liquid")[] {
  const value = phases ?? "VL";
  const result: ("vapor" | "liquid")[] = [];
  if (value.includes("V")) result.push("vapor");
  if (value.includes("L")) result.push("liquid");
  return result;
}

export default function CompoundsView() {
  const rev = useStudioStore((s) => s.rev);
  const manifest = useStudioStore((s) => s.manifest);
  const [managedState, setManagedState] = useState<{
    forRev: number;
    data: DatabankPackagesResponse;
  }>();
  const [epcSaftMethod, setEpcSaftMethod] = useState<MethodInfo>();
  const [names, setNames] = useState(new Map<string, string>());
  const [editor, setEditor] = useState<ExistingPackage | null>();
  useEffect(() => {
    const c = new AbortController();
    listPackages(c.signal)
      .then((data) => {
        if (!c.signal.aborted) setManagedState({ forRev: rev, data });
      })
      .catch(() => {
        if (!c.signal.aborted) setManagedState(undefined);
      });
    return () => c.abort();
  }, [rev, editor]);

  const editable =
    managedState?.forRev === rev ? managedState.data.packages : [];
  const manifestPackages = (manifest?.property_packages ??
    []) as PropertyPackageWithProvenance[];
  const manifestNames = new Set(manifestPackages.map((p) => p.name));
  const unbuiltPackages = editable.filter(
    (item) => !manifestNames.has(item.name),
  );
  const hasEpcSaft =
    manifestPackages.some((p) => p.provenance != null) ||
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
        })
        .catch(() => {
          if (!c.signal.aborted) setEpcSaftMethod(undefined);
        });
    } else {
      setEpcSaftMethod(undefined);
    }
    for (const id of ids) {
      getCompound(id, c.signal)
        .then(remember)
        .catch(() => {});
    }
    return () => c.abort();
  }, [managedState, rev, hasEpcSaft]);

  const displayEquation = (
    pkg: PropertyPackageWithProvenance,
    code?: string | null,
  ) => {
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

  const compounds = [
    ...new Set([
      ...manifestPackages.flatMap((p) => p.components),
      ...unbuiltPackages.flatMap((u) => u.spec.components),
    ]),
  ];
  const epcSaftBuiltPackages = manifestPackages.filter(
    (p) =>
      p.provenance != null ||
      editable.some(
        (item) => item.name === p.name && item.spec.method === "epc_saft",
      ),
  );
  const epcSaftUnbuiltNames = unbuiltPackages
    .filter((u) => u.spec.method === "epc_saft")
    .map((u) => u.name);
  const hasAnyPackages =
    manifestPackages.length > 0 || unbuiltPackages.length > 0;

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
      {!hasAnyPackages ? (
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
                {manifestPackages.map((p) => (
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
                {unbuiltPackages.map((item) => {
                  const assigned = manifest?.units
                    ?.filter((u) => u.property_package === item.name)
                    .map((u) => u.name);
                  return (
                    <tr key={item.name} data-package-status="unbuilt">
                      <th>
                        <span className="db-pkg-cell">
                          <span>{packageLabel(item.name)}</span>
                          <span className="db-tag" data-status="unbuilt">
                            Not built
                          </span>
                          <button
                            disabled={editor !== undefined}
                            onClick={() =>
                              setEditor({
                                ...item,
                                type_id: defaultTypeId(item.spec.method),
                              })
                            }
                          >
                            Edit
                          </button>
                        </span>
                      </th>
                      <td>{equationLabel(item.spec.method)}</td>
                      <td>
                        {item.spec.state
                          ? (states[item.spec.state] ?? label(item.spec.state))
                          : "—"}
                      </td>
                      <td>{equipment(assigned)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <EngineVerification
            packages={epcSaftBuiltPackages}
            unbuiltNames={epcSaftUnbuiltNames}
            epcSaftMethod={epcSaftMethod}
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
                      {[
                        ...manifestPackages
                          .filter((p) => p.components.includes(c))
                          .map((p) => packageLabel(p.name)),
                        ...unbuiltPackages
                          .filter((u) => u.spec.components.includes(c))
                          .map((u) => packageLabel(u.name)),
                      ].join(", ")}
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
                {manifestPackages.flatMap((p) =>
                  p.phases.map((ph) => (
                    <tr key={p.name + ":" + ph.name}>
                      <th>{label(ph.kind === "other" ? ph.name : ph.kind)}</th>
                      <td>{packageLabel(p.name)}</td>
                      <td>{displayEquation(p, ph.eos)}</td>
                    </tr>
                  )),
                )}
                {unbuiltPackages.flatMap((u) =>
                  unbuiltPhaseKinds(u.spec.phases).map((kind) => (
                    <tr
                      key={u.name + ":" + kind}
                      data-package-status="unbuilt"
                    >
                      <th>{label(kind)}</th>
                      <td>
                        {packageLabel(u.name)}{" "}
                        <span className="db-tag" data-status="unbuilt">
                          Not built
                        </span>
                      </td>
                      <td>{equationLabel(u.spec.method)}</td>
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
