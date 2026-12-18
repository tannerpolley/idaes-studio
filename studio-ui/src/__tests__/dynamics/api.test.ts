import { afterEach, expect, it, vi } from "vitest";
import { dynamics } from "../../api/dynamics";
import { spec, step } from "./fixture";
afterEach(() => {
  vi.unstubAllGlobals();
  sessionStorage.clear();
});
it("authenticates reads and sends only present trial fields", async () => {
  sessionStorage.setItem("studio.token", "secret");
  const fetch = vi.fn().mockImplementation(async () => Response.json({}));
  vi.stubGlobal("fetch", fetch);
  const base = { rev: 1, state_seq: 2 };
  const input = {
    ...base,
    snapshot: null,
    dynamic: {
      ...spec,
      disturbances: [{ ...step, target: { ...step.target, component: null } }],
    },
  };
  await dynamics.config();
  await dynamics.seed(input);
  await dynamics.run({ ...base, snapshot: "saved", wait: false });
  await dynamics.step({ ...input, step });
  await dynamics.trajectory({ run_id: "a/b" });
  await dynamics.snapshots();
  expect(
    fetch.mock.calls.map(([path, init]) => [
      path,
      init.method,
      init.headers.Authorization,
      init.body && JSON.parse(init.body),
    ]),
  ).toEqual([
    ["/api/dynamics/config", "GET", "Bearer secret", undefined],
    ["/api/dynamics/seed", "POST", "Bearer secret", { ...base, dynamic: spec }],
    [
      "/api/dynamics/run",
      "POST",
      "Bearer secret",
      { ...base, snapshot: "saved", wait: false },
    ],
    [
      "/api/dynamics/step-test",
      "POST",
      "Bearer secret",
      { ...base, dynamic: spec, step },
    ],
    ["/api/dynamics/runs/a%2Fb", "GET", "Bearer secret", undefined],
    ["/api/snapshots", "GET", "Bearer secret", undefined],
  ]);
});
it("normalizes request validation and preserves service errors", async () => {
  const error = { code: "JOB_RUNNING", message: "Busy", details: {} };
  const detail = [{ loc: ["body", "dynamic", "t_end"], msg: "Required" }];
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValueOnce(Response.json({ error }, { status: 409 }))
      .mockResolvedValueOnce(Response.json({ detail }, { status: 422 })),
  );
  await expect(dynamics.config()).rejects.toEqual(error);
  await expect(dynamics.config()).rejects.toEqual({
    code: "VALIDATION_ERROR",
    message: "dynamic · t_end · Required",
    details: { detail },
  });
});
