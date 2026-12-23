import { useEffect, useMemo, useState } from "react";
import type { PropertyPackageInfo } from "../../api/contracts";
import {
  validatePackage,
  type BipRow,
  type PackageSpec,
  type SourceInfo,
} from "../../api/databank";
import { packageLabel } from "../../utils/engineeringFormat";
import { formatNumericValue, sourceLabel } from "./labels";

function PackagePairs({
  pkg,
  spec,
  specsStatus,
  sources,
  nameOf,
}: {
  pkg: PropertyPackageInfo;
  spec?: PackageSpec;
  specsStatus: "loading" | "loaded" | "error";
  sources: SourceInfo[];
  nameOf: (id: string) => string;
}) {
  const componentCount = spec?.components.length ?? pkg.components.length;
  const specKey =
    spec && spec.components.length >= 2 ? JSON.stringify(spec) : "";
  const stableSpec = useMemo(
    () => (specKey ? (JSON.parse(specKey) as PackageSpec) : undefined),
    [specKey],
  );
  const [bipState, setBipState] = useState<
    | { key: string; status: "loaded"; rows: BipRow[] }
    | { key: string; status: "error" }
  >();

  useEffect(() => {
    if (!stableSpec) return;
    const c = new AbortController();
    validatePackage(stableSpec, c.signal)
      .then((res) => {
        if (!c.signal.aborted)
          setBipState({ key: specKey, status: "loaded", rows: res.bips });
      })
      .catch(() => {
        if (!c.signal.aborted) setBipState({ key: specKey, status: "error" });
      });
    return () => c.abort();
  }, [stableSpec, specKey]);

  if (componentCount < 2) {
    return (
      <p className="db-muted db-bip-note">
        Single-compound package — no binary interaction pairs.
      </p>
    );
  }
  if (specsStatus === "loading") {
    return (
      <p role="status" className="db-muted db-bip-note">
        Loading binary interactions…
      </p>
    );
  }
  if (specsStatus === "error" || !stableSpec) {
    return (
      <p className="db-muted db-bip-note">Could not load binary interactions.</p>
    );
  }
  if (!bipState || bipState.key !== specKey) {
    return (
      <p role="status" className="db-muted db-bip-note">
        Loading binary interactions…
      </p>
    );
  }
  if (bipState.status === "error") {
    return (
      <p className="db-muted db-bip-note">Could not load binary interactions.</p>
    );
  }
  if (!bipState.rows.length) {
    return (
      <p className="db-muted db-bip-note">No binary interaction pairs.</p>
    );
  }

  const cardSources: SourceInfo[] = [
    ...sources,
    ...(pkg.provenance?.sources ?? [])
      .filter((s) => !sources.some((src) => src.id === s.id))
      .map((s) => ({ id: s.id, title: s.title, license: "", url: "" })),
  ];

  return (
    <div className="db-scroll db-bip-wrap">
      <table
        className="db-bip-table"
        aria-label={`${packageLabel(pkg.name)} binary interactions`}
      >
        <thead>
          <tr>
            <th>Pair</th>
            <th className="db-num">kᵢⱼ</th>
            <th>Origin</th>
          </tr>
        </thead>
        <tbody>
          {bipState.rows.map((row) => {
            const cell = row.cells.kij ?? Object.values(row.cells)[0];
            const origin = cell?.origin ?? "default";
            return (
              <tr key={row.pair.join(":")}>
                <th>{row.pair.map(nameOf).join(" / ")}</th>
                <td className="db-num db-mono">
                  {formatNumericValue(cell?.value)}
                </td>
                <td>
                  {origin === "override" ? (
                    <span className="db-tag" data-bip-origin="override">
                      Entered by user
                    </span>
                  ) : origin === "databank" ? (
                    <span className="db-bip-origin">
                      <span className="db-tag" data-bip-origin="databank">
                        Sourced
                      </span>
                      {row.source ? (
                        <span>{sourceLabel(row.source, cardSources)}</span>
                      ) : null}
                    </span>
                  ) : (
                    <span className="db-tag" data-bip-origin="default">
                      No sourced value, using 0
                    </span>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function PackageCard({
  pkg,
  spec,
  specsStatus,
  sources,
  nameOf,
}: {
  pkg: PropertyPackageInfo;
  spec?: PackageSpec;
  specsStatus: "loading" | "loaded" | "error";
  sources: SourceInfo[];
  nameOf: (id: string) => string;
}) {
  const prov = pkg.provenance;
  const provSources = prov?.sources ?? [];
  return (
    <div className="db-provenance-card">
      <div className="db-provenance-head">
        <strong>{packageLabel(pkg.name)}</strong>
        {prov ? (
          <span className="db-provenance-engine">
            <span className="db-muted">Engine:</span>{" "}
            <span className="db-mono">{prov.engine}</span>
          </span>
        ) : (
          <span className="db-muted">Engine identity not reported.</span>
        )}
      </div>
      {prov &&
        (provSources.length ? (
          <div className="db-scroll">
            <table className="db-sources-table" aria-label="Parameter sources">
              <thead>
                <tr>
                  <th>Parameter source</th>
                  <th>Packet</th>
                  <th>Fingerprint</th>
                </tr>
              </thead>
              <tbody>
                {provSources.map((s) => (
                  <tr key={s.id + ":" + s.fingerprint}>
                    <th>{s.title}</th>
                    <td className="db-mono">{s.id}</td>
                    <td className="db-mono">{s.fingerprint}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="db-muted">No parameter sources reported.</p>
        ))}
      <PackagePairs
        pkg={pkg}
        spec={spec}
        specsStatus={specsStatus}
        sources={sources}
        nameOf={nameOf}
      />
    </div>
  );
}
