import { useEffect, useState } from "react";
import {
  getCompound,
  getInfo,
  listPackages,
  type DatabankPackagesResponse,
} from "../../api/databank";
import { PackageEditor, type ExistingPackage } from "../databank/PackageEditor";
import { equationLabel, states } from "../databank/labels";
import type { ReactionInfo } from "../../api/contracts";
import { useStudioStore } from "../../state/studioStore";
import {
  componentLabel,
  formatUnitName,
  label,
  packageLabel,
} from "../../utils/engineeringFormat";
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
  const [managed, setManaged] = useState<DatabankPackagesResponse>();
  const [names, setNames] = useState(new Map<string, string>());
  const [editor, setEditor] = useState<ExistingPackage | null>();
  useEffect(() => {
    const c = new AbortController();
    listPackages(c.signal)
      .then((data) => {
        if (!c.signal.aborted) setManaged(data);
      })
      .catch(() => {
        if (!c.signal.aborted) setManaged(undefined);
      });
    return () => c.abort();
  }, [rev, editor]);
  useEffect(() => {
    if (managed?.rev !== rev) return;
    const c = new AbortController();
    const ids = new Set<string>();
    const fluids = new Set<string>();
    for (const { spec } of managed.packages) {
      const target = spec.method === "helmholtz" ? fluids : ids;
      for (const id of spec.components) target.add(id);
    }
    const remember = ({ id, name }: { id: string; name: string }) => {
      if (!c.signal.aborted) setNames((prev) => new Map(prev).set(id, name));
    };
    if (fluids.size) {
      getInfo(c.signal)
        .then((info) =>
          info.helmholtz_fluids
            .filter((f) => fluids.has(f.id))
            .forEach(remember),
        )
        .catch(() => {});
    }
    for (const id of ids) {
      getCompound(id, c.signal)
        .then(remember)
        .catch(() => {});
    }
    return () => c.abort();
  }, [managed, rev]);
  const editable = managed?.rev === rev ? managed.packages : [];
  const displayEquation = (name: string, code?: string | null) => {
    const method = editable.find((item) => item.name === name)?.spec.method;
    if (code === "other" && (method === "nrtl" || method === "uniquac"))
      return equationLabel(method);
    return code ? equationLabel(code) : "—";
  };
  const manifest = useStudioStore((s) => s.manifest);
  const packages = manifest?.property_packages ?? [],
    reactions = manifest?.reaction_packages ?? [];
  const equipment = (names?: string[]) =>
    names
      ?.map((n) =>
        formatUnitName(n, manifest?.units?.find((u) => u.name === n)?.type_id),
      )
      .join(", ") || "—";
  const compounds = [...new Set(packages.flatMap((p) => p.components))];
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
          <table>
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
                    {packageLabel(p.name)}{" "}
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
                  </th>
                  <td>
                    {[
                      ...new Set(
                        p.phases.flatMap((ph) =>
                          ph.eos ? [displayEquation(p.name, ph.eos)] : [],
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
          <h3>Compounds</h3>
          <table>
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
          <h3>Phases</h3>
          <table>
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
                    <td>{displayEquation(p.name, ph.eos)}</td>
                  </tr>
                )),
              )}
            </tbody>
          </table>
        </>
      )}
      <h3>Reaction Packages</h3>
      {reactions.length ? (
        <table>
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
      ) : (
        <p>No reaction packages assigned.</p>
      )}
    </article>
  );
}
