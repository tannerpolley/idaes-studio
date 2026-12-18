import { useEffect, useState } from "react";
import { api } from "../../api/http";
import {
  parseRecoveryStage,
  recoveryApi,
  type AdvisorReport,
  type RecoveryReport,
  type RemediationAction,
} from "../../api/recovery";
import { useStudioStore } from "../../state/studioStore";
import { plain } from "./labels";

function appliedResult(status: string, message: string) {
  return status === "converged"
    ? "Applied — solved"
    : "Applied — still not converged: " + plain(message);
}

export function useRecovery() {
  const active = useStudioStore((s) => s.activeJob);
  const preview = useStudioStore((s) => s.paretoPreviewSnapshot);
  const [jobId, setJobId] = useState<string | null>(null);
  const [report, setReport] = useState<RecoveryReport>();
  const [advice, setAdvice] = useState<AdvisorReport>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState("");
  const [undoId, setUndoId] = useState<string>();
  const locked = !!(busy || preview || active || jobId);
  useEffect(() => {
    let current = true;
    async function latest() {
      const [last] = await recoveryApi.jobs(1);
      if (last && current) {
        const previous = await recoveryApi.report(last.job_id);
        if (current) setReport(previous);
      }
    }
    if (!jobId && !report)
      latest().catch(() => {
        if (current) setError("Could not load the last recovery report.");
      });
    return () => {
      current = false;
    };
  }, [jobId, report]);

  async function check(depth: "quick" | "full") {
    setAdvice(await recoveryApi.advise({ depth }));
  }
  async function perform(operation: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await operation();
    } catch {
      setError("Request failed. Check the connection and try again.");
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    if (!jobId || active) return;
    // A short job can finish before the run request returns. Check the server
    // while waiting for the first progress event in that case.
    let current = true;
    let timer: ReturnType<typeof setTimeout>;
    let reportReceived = false;
    async function finish() {
      const next = await recoveryApi.report(jobId!);
      if (!current) return;
      reportReceived = true;
      setReport(next);
      // Only remediation jobs retain an undo record while the solve runs.
      if (undoId) setResult(appliedResult(next.status, next.message));
      const quick = await recoveryApi.advise({ depth: "quick" });
      if (current) {
        setAdvice(quick);
        setJobId(null);
      }
    }
    async function refresh() {
      try {
        await finish();
      } catch (e) {
        if (!current) return;
        if ((e as { status?: number }).status === 404) {
          try {
            if ((await api.status()).active_job?.job_id === jobId) {
              if (current) timer = setTimeout(refresh, 1000);
              return;
            }
          } catch {
            /* Report the failed refresh below. */
          }
        }
        if (current) {
          if (undoId && !reportReceived) setResult("Applied");
          setError("Could not refresh recovery results.");
          setJobId(null);
        }
      }
    }
    void refresh();
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [jobId, active, undoId]);
  function run() {
    return perform(async () => {
      const response = await recoveryApi.run({ wait: false });
      if (response.error) {
        setError(plain(response.error.message));
        return;
      }
      setReport(response.report ?? undefined);
      setAdvice(undefined);
      setResult("");
      setUndoId(undefined);
      setJobId(response.job_id);
    });
  }
  function mutate(operation: () => Promise<void>) {
    return perform(async () => {
      try {
        await operation();
      } catch (e) {
        if (
          (e as { status?: number }).status !== 409 &&
          !(e instanceof Error && /^409\b/.test(e.message))
        )
          throw e;
        setResult("Advice is out of date — check again");
        setAdvice(undefined);
        await check("quick");
      }
    });
  }
  function apply(action: RemediationAction) {
    if (!advice) return;
    return mutate(async () => {
      const response = await recoveryApi.remediate({
        action,
        expected_rev: advice.rev,
        expected_state_seq: advice.state_seq,
      });
      if (response.status !== "applied" && !response.patch?.ok) {
        setResult("Not applied: " + plain(response.message));
        return;
      }
      setAdvice(undefined);
      setUndoId(response.remediation_id);
      const run = response.run;
      if (response.status === "failed") {
        setResult("Applied — solve did not start: " + plain(response.message));
      } else if (!run) {
        setResult("Applied");
      } else if (
        run.job_id &&
        (run.status === "queued" || run.status === "running")
      ) {
        setReport(undefined);
        setJobId(run.job_id);
        setResult("Applied — solving…");
      } else {
        if (run.report) setReport(run.report);
        setResult(
          appliedResult(
            run.report?.status ?? run.status,
            run.report?.message ?? response.message,
          ),
        );
      }
    });
  }
  function undo() {
    if (!undoId) return;
    return mutate(async () => {
      const response = await recoveryApi.rollback({ remediation_id: undoId });
      setResult(plain(response.message));
      if (response.status === "rolled_back") {
        setUndoId(undefined);
        await check("quick");
      }
    });
  }
  function restore(name: string) {
    return perform(async () => {
      await api.snapshots({ action: "restore", name });
      setResult("Restore point loaded.");
      setUndoId(undefined);
      setAdvice(undefined);
      await check("quick");
    });
  }
  return {
    locked,
    run,
    report,
    advice,
    check: (depth: "quick" | "full") => perform(() => check(depth)),
    apply,
    restore,
    undo: undoId ? undo : undefined,
    result,
    error,
    running:
      active?.job_id === jobId && active
        ? parseRecoveryStage(active.stage)
        : null,
  };
}
