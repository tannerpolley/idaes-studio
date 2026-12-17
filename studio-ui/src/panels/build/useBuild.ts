import { useEffect, useMemo, useState } from "react";
import type {
  BuildPlan,
  JsonValue,
  PatchResult,
  PlanRequest,
} from "../../api/contracts";
import { api } from "../../api/http";
import * as commands from "../../state/commands";
import {
  refreshModel,
  refreshStatus,
  setStudio,
  useStudioStore,
} from "../../state/studioStore";
import {
  formatStreamName,
  formatUnitName,
} from "../../utils/engineeringFormat";

export const planners = {
  auto: "Automatic",
  builtin: "Built-in Engineering Planner",
  anthropic: "Anthropic",
  openai: "OpenAI Compatible",
  local: "Local Model",
};

// Topology may contain keyed maps, lists of names, or full records.
function namesOf(items: JsonValue | undefined, format: typeof formatUnitName) {
  return Object.entries(items ?? {}).map(([key, item]) => {
    const record =
      item && typeof item === "object" && !Array.isArray(item) ? item : {};
    const id =
      Array.isArray(items) && typeof item === "string"
        ? item
        : String(record.name ?? key);
    return [
      id,
      format(
        id,
        typeof record.type_id === "string" ? record.type_id : undefined,
      ),
    ];
  });
}

export function useBuild() {
  const locked = useStudioStore(
    (s) => !!(s.activeJob || s.staleWhileRunning || s.paretoPreviewSnapshot),
  );
  const lastBuild = useStudioStore((s) => s.lastBuild);
  const [plan, setPlan] = useState<BuildPlan | null>(null);
  const [edits, setEdits] = useState<Record<string, number>>({});
  const [preview, setPreview] = useState<PatchResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const values = useMemo(
    () =>
      Object.fromEntries(
        plan?.assumptions?.map((a) => [a.key, edits[a.key] ?? a.value]) ?? [],
      ),
    [plan, edits],
  );
  const valid = Object.values(values).every(Number.isFinite);

  useEffect(() => {
    if (!plan || !valid || (!Object.keys(edits).length && plan.preview)) return;
    let current = true;
    const timer = setTimeout(async () => {
      try {
        const result = await api.previewPlan({ plan, values });
        if (current) setPreview(result);
      } catch {
        if (current)
          setError(
            "Could not check the changes. Edit an assumption or create a new plan.",
          );
      }
    }, 400);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [plan, edits, valid, values]);

  function edit(key: string, value: number) {
    setPreview(null);
    setError("");
    setEdits((previous) => ({ ...previous, [key]: value }));
  }

  function discard() {
    setPlan(null);
    setPreview(null);
    setNotice("");
    setError("");
    setEdits({});
  }

  async function createPlan(request: PlanRequest) {
    const topology = useStudioStore.getState().projection?.topology;
    setBusy(true);
    discard();
    try {
      const names = Object.fromEntries([
        ...namesOf(topology?.units, formatUnitName),
        ...namesOf(topology?.arcs, formatStreamName),
      ]);
      const response = await api.plan({ ...request, names });
      setNotice(
        response.message ||
          (response.plan
            ? ""
            : "Describe the equipment and the change you want to make."),
      );
      setPlan(response.plan ?? null);
      setPreview(response.plan?.preview ?? null);
    } catch {
      setError("Could not create a plan. Try again or choose another planner.");
    } finally {
      setBusy(false);
    }
  }

  const canBuild = !!(
    plan &&
    valid &&
    preview?.ok &&
    !preview.errors?.length &&
    !busy &&
    !locked &&
    !error
  );
  async function build() {
    if (!plan || !canBuild) return;
    setBusy(true);
    try {
      const result = await api.build({ plan, values });
      if (!result.ok || result.errors?.length) {
        setPreview(result);
        return;
      }
      setStudio((s) => ({
        rev: Math.max(s.rev, result.rev),
        lastBuild: { rev: result.rev, summary: plan.summary },
      }));
      discard();
      const refreshed = await Promise.allSettled([
        refreshModel(),
        refreshStatus(),
      ]);
      if (refreshed.some((r) => r.status === "rejected"))
        setError("Could not refresh the flowsheet. Reload to see the changes.");
    } catch (e) {
      if (e instanceof Error && /^409\b/.test(e.message)) {
        discard();
        setError("The flowsheet changed. Create the plan again.");
      } else setError("Could not apply the changes. Create a new plan.");
    } finally {
      setBusy(false);
    }
  }

  async function undoBuild() {
    if (!lastBuild || busy || locked) return;
    if (useStudioStore.getState().rev !== lastBuild.rev) {
      setError("Other changes followed this build. Use Edit → Undo.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      await commands.undo();
      setStudio({ lastBuild: null });
      setNotice("Build undone");
    } catch {
      setError(
        "Could not undo the build. Check the flowsheet before trying again.",
      );
    } finally {
      setBusy(false);
    }
  }
  return {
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
  };
}
