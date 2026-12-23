import { act, cleanup, render } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import SolverChart from "../../panels/SolverChart";
import SummaryReport from "../../panels/workspace/SummaryReport";
import { StatusStrip } from "../../shell/StatusStrip";
import {
  applyWsEvent,
  initialState,
  setStudio,
} from "../../state/studioStore";

afterEach(() => {
  cleanup();
  setStudio(initialState, true);
});

it("never presents a solution that the Engine refused as a solver success", () => {
  act(() =>
    setStudio((s) =>
      applyWsEvent(s, {
        type: "solve_finished",
        rev: 3,
        state_seq: 3,
        actor: "human",
        seq: 10,
        job_id: "a",
        timestamp: "2026-01-01T00:00:09Z",
        status: "failed",
        kind: "solve",
        termination_condition: "propertyEvaluationError",
        iterations: 5,
        primal_infeasibility: 1e-12,
        error: {
          code: "SOLVE_FAILED",
          message: "The heat capacity data of Benzene apply from 50 to 1000 K.",
        },
      }),
    ),
  );
  for (const View of [StatusStrip, SummaryReport, SolverChart]) {
    render(<View />);
    const text = document.body.textContent!;
    if (View !== SolverChart)
      expect(text).toContain("Did not converge: values shown are not a solution");
    if (View !== StatusStrip)
      expect(text).toContain(
        "Solver stopped: property evaluation error. The final iterate was not loaded.",
      );
    expect(text).not.toMatch(/IPOPT converged|Converged/);
    cleanup();
  }
});
