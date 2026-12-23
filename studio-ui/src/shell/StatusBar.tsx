import { setUnitSystem } from "../state/commands";
import {
  isUnverified,
  setStudio,
  useStudioStore,
  type UnitSystem,
} from "../state/studioStore";
import { unitSystemLabels } from "../utils/unitSystem";
import { stageLabel } from "../utils/solve";
import { label, packageLabel } from "../utils/engineeringFormat";
import { fixedLimitWarnings } from "../utils/limitWarnings";
import { phaseEquationLabel } from "../panels/databank/labels";
import "./shell.css";

export function SystemSelect({ name = "Unit System" }: { name?: string }) {
  const system = useStudioStore((s) => s.unitSystem);
  return (
    <select
      aria-label={name}
      value={system}
      onChange={(e) => setUnitSystem(e.target.value as UnitSystem)}
    >
      {Object.entries(unitSystemLabels).map(([value, title]) => (
        <option key={value} value={value}>
          {title}
        </option>
      ))}
    </select>
  );
}
export function StatusBar() {
  const {
    activeJob,
    solveStatus,
    manifest,
    projection,
    diagnostics,
    connected,
    aiDrawerOpen,
    mcpClient,
    recentMcpEditUnitIds,
  } = useStudioStore();
  const unverified = useStudioStore(isUnverified);
  const packages = [...(manifest?.property_packages ?? [])]
    .sort((a, b) => (b.used_by?.length ?? 0) - (a.used_by?.length ?? 0))
    .map((p) =>
      [
        packageLabel(p.name),
        ...new Set(
          p.phases.flatMap((ph) =>
            ph.eos ? [phaseEquationLabel(p, ph.eos)] : [],
          ),
        ),
      ].join(" · "),
    );
  const dof = projection?.dof;
  const hasLimitWarnings =
    fixedLimitWarnings(diagnostics ?? projection?.diagnostics).length > 0;
  const indicator =
    dof == null
      ? ""
      : dof < 0 ||
          (!activeJob &&
            (hasLimitWarnings ||
              (solveStatus && solveStatus !== "converged")))
        ? "oc"
        : dof > 0 || activeJob || unverified
          ? "uc"
          : "ok";
  return (
    <footer className="statusbar">
      <span className="status-solve">
        Solver:{" "}
        {activeJob
          ? "Running · " + stageLabel(activeJob.stage)
          : solveStatus
            ? label(solveStatus)
            : unverified
              ? "Not solved"
              : "Idle"}
      </span>
      <i className={"status-indicator " + indicator} />
      <span className="status-package" title={packages.join("\n")}>
        Property Package: {packages[0] ?? "—"}
      </span>
      <SystemSelect />
      <span>{connected ? "Connected" : "Disconnected"}</span>
      <button
        className="ai-badge"
        aria-pressed={aiDrawerOpen}
        onClick={() => setStudio({ aiDrawerOpen: !aiDrawerOpen })}
      >
        {(mcpClient || recentMcpEditUnitIds.length > 0) && (
          <i className="dot" />
        )}
        AI Assistant
      </button>
    </footer>
  );
}
