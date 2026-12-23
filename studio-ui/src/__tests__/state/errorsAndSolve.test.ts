import { describe, expect, it } from "vitest";
import { parseError } from "../../utils/errors";
import { solveSummary, stageLabel } from "../../utils/solve";

const BANNED =
  /\bMCP\b|\bJSON\b|\bAPI\b|\bschema\b|\bendpoint\b|\bpatch\b|\bop\b|fs\.|m\.dual|properties\[0|T_FEED|TOL_BOT|\ba0\d\b|idaes\.models|StoichiometricReactor|GenericParameterBlock|_unit\b/;

describe("parseError", () => {
  it("turns a recorded 422 JSON body into a plain sentence with no status code or braces", () => {
    const raw = new Error(
      `422 {"error":{"code":"VALIDATION_ERROR","message":"Model has 1 degrees of freedom in simulate mode","details":{}}}`,
    );
    const parsed = parseError(raw);
    expect(parsed).toEqual({
      text: "1 specification is missing",
      code: "VALIDATION_ERROR",
      action: "diagnostics",
    });
    expect(parsed.text).not.toMatch(/422|[{}]/);
    expect(parsed.text).not.toMatch(BANNED);
  });

  it("translates overspecified DoF, 409 conflicts, job running, and hooks attribute errors", () => {
    expect(
      parseError(
        new Error(
          `422 {"error":{"code":"VALIDATION_ERROR","message":"Model has -2 degrees of freedom in simulate mode","details":{}}}`,
        ),
      ),
    ).toEqual({
      text: "2 extra specifications must be released",
      code: "VALIDATION_ERROR",
      action: "diagnostics",
    });

    expect(
      parseError(
        new Error(
          `409 {"error":{"code":"REV_CONFLICT","message":"Expected rev 3, got 4","details":{}}}`,
        ),
      ),
    ).toEqual({
      text: "Model changed; refreshed",
      code: "REV_CONFLICT",
      action: "reload",
    });

    expect(
      parseError(
        new Error(
          `409 {"error":{"code":"JOB_RUNNING","message":"A Studio job is running","details":{}}}`,
        ),
      ),
    ).toEqual({
      text: "A solver run is already in progress",
      code: "JOB_RUNNING",
    });

    const hookErr = parseError(
      new Error(
        `422 {"error":{"code":"BUILD_ERROR","message":"'FlowsheetBlockData' object has no attribute 'TOL_BOT'","details":{}}}`,
      ),
      { removedUnits: ["TOL_BOT"] },
    );
    expect(hookErr).toEqual({
      text: "Toluene Bottoms is used by this project's own model code, so it can't be removed here",
      code: "BUILD_ERROR",
      action: "files",
    });
    expect(hookErr.text).not.toMatch(BANNED);
  });

  it("does not mislabel unrelated attribute errors as delete hook refusals", () => {
    const unrelated = parseError(
      new Error(
        `422 {"error":{"code":"BUILD_ERROR","message":"'NoneType' object has no attribute 'component_list'","details":{}}}`,
      ),
    );
    expect(unrelated.text).not.toContain("can't be removed here");
    expect(unrelated.text).not.toMatch(/422|[{}]/);
    expect(unrelated.text).not.toMatch(BANNED);
    expect(unrelated.action).toBeUndefined();

    const mismatched = parseError(
      new Error(
        `422 {"error":{"code":"BUILD_ERROR","message":"'NoneType' object has no attribute 'component_list'","details":{}}}`,
      ),
      { removedUnits: ["TOL_BOT"] },
    );
    expect(mismatched.text).not.toContain("can't be removed here");
    expect(mismatched.action).toBeUndefined();
  });

  it("strips status codes, braces, Value error prefix, and banned tokens from FastAPI and generic errors", () => {
    const validation = parseError(
      new Error(
        `422 {"detail":[{"loc":["body","ops"],"msg":"Input should be a valid number"}]}`,
      ),
    );
    expect(validation.text).toBe("Input should be a valid number");
    expect(validation.text).not.toMatch(/422|[{}]/);
    expect(validation.text).not.toMatch(BANNED);

    const pydanticValueError = parseError(
      new Error(
        `422 {"detail":[{"type":"value_error","loc":["body","ops",0],"msg":"Value error, Lower bound exceeds upper bound","input":{"lb":10,"ub":5}}]}`,
      ),
    );
    expect(pydanticValueError.text).toBe("Lower bound exceeds upper bound");
    expect(pydanticValueError.text).not.toMatch(/422|409|[{}]|Value error/i);
    expect(pydanticValueError.text).not.toMatch(BANNED);

    const messy = parseError(
      new Error("500 {MCP JSON API patch failed on fs.T_FEED.properties[0].T}"),
    );
    expect(messy.text).not.toMatch(/500|[{}]/);
    expect(messy.text).not.toMatch(BANNED);
  });
});

describe("stageLabel and solveSummary", () => {
  it("formats solve stages and summaries cleanly with zero banned words", () => {
    for (const [raw, expected] of [
      ["precheck", "Checking model"],
      ["warm_start", "Warm-starting recycle loops"],
      ["initialize", "Initializing equipment"],
      ["scaling", "Scaling variables and equations"],
      ["primary", "Solving flowsheet"],
      ["homotopy", "Running continuation"],
      ["skip_scaler_H101", "Skipping scaler for Reactor Preheater"],
      ["pareto_0", "Trade-off point 1"],
    ] as const) {
      const label = stageLabel(raw);
      expect(label).toBe(expected);
      expect(label).not.toMatch(BANNED);
    }

    const converged = solveSummary({
      kind: "solve",
      status: "converged",
      rev: 3,
      iterations: 5,
      termination: null,
      primalInfeasibility: 5.8e-13,
      iterateRecovered: false,
      seconds: 5.3,
      message: null,
    });
    expect(converged).toBe("Converged · 5 iterations · primal infeasibility 5.8e-13 · 5.3 s");
    expect(converged).not.toMatch(BANNED);

    const initialized = solveSummary({
      kind: "initialize",
      status: "converged",
      rev: 3,
      iterations: null,
      termination: null,
      primalInfeasibility: null,
      iterateRecovered: false,
      seconds: 12.4,
      message: null,
    });
    expect(initialized).toBe("Initialized · 12 s");
    expect(initialized).not.toMatch(BANNED);

    expect(solveSummary(null)).toBe("");
  });
});
