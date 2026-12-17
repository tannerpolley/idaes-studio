import type { ReactionInfo } from "../../api/contracts";
import { useStudioStore } from "../../state/studioStore";
import {
  componentLabel,
  eosLabel,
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
const basis: Record<string, string> = {
  FTPx: "Total flow, temperature, pressure, composition",
  FPhx: "Total flow, pressure, enthalpy, composition",
  FcTP: "Component flows, temperature, pressure",
  FcPh: "Component flows, pressure, enthalpy",
  FpcTP: "Phase component flows, temperature, pressure",
};
export default function CompoundsView() {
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
      <h2>Property Packages</h2>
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
                  <th>{packageLabel(p.name)}</th>
                  <td>
                    {[
                      ...new Set(
                        p.phases.flatMap((ph) =>
                          ph.eos ? [eosLabel(ph.eos)] : [],
                        ),
                      ),
                    ].join(", ") || "—"}
                  </td>
                  <td>
                    {p.state_definition
                      ? (basis[p.state_definition] ?? label(p.state_definition))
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
                  <th>{componentLabel(c)}</th>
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
                    <td>{ph.eos ? eosLabel(ph.eos) : "—"}</td>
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
