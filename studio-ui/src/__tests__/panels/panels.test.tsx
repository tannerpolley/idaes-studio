import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { api } from "../../api/http";
import {
  initialState,
  setStudio,
  useStudioStore,
} from "../../state/studioStore";
import { setUnitSystem } from "../../state/commands";
import panels from "../../panels";
import type { ModelProjection } from "../../api/contracts";
const model: ModelProjection = {
  rev: 4,
  state_seq: 2,
  dof: 0,
  struct_hash: "abc",
  variables: [{ name: "fs.H.T", value: 300, fixed: true }],
};
beforeEach(() =>
  setStudio({ ...initialState, projection: model, rev: 4, stateSeq: 2 }),
);
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
it("previews a spec flip before committing the same batch", async () => {
  const Panel = panels["Specifications"];
  const patch = vi
    .spyOn(api, "patch")
    .mockResolvedValueOnce({
      ...model,
      dry_run: true,
      ok: true,
      dof_before: 0,
      dof_after: 1,
      warnings: ["DM underconstrained"],
    })
    .mockResolvedValueOnce({ ...model, rev: 5, dry_run: false, ok: true });
  vi.spyOn(api, "model").mockResolvedValue({ ...model, rev: 5 });
  render(<Panel />);
  fireEvent.change(screen.getByLabelText(/ specification$/), {
    target: { value: "Calculated" },
  });
  expect(screen.getByText("Commit").hasAttribute("disabled")).toBe(true);
  await screen.findByText("Degrees of Freedom 0 → 1");
  expect(screen.getByText("DM underconstrained")).toBeTruthy();
  const body = {
    expected_rev: 4,
    ops: [{ op: "unfix_spec", target: "fs.H.T" }],
  };
  expect(patch).toHaveBeenCalledExactlyOnceWith({ ...body, dry_run: true });
  fireEvent.click(screen.getByText("Commit"));
  await waitFor(() => expect(useStudioStore.getState().rev).toBe(5));
  expect(patch).toHaveBeenLastCalledWith(body);
});
it("discards a preview when the draft changes", async () => {
  const Panel = panels["Specifications"];
  vi.spyOn(api, "patch").mockResolvedValue({
    ...model,
    dry_run: true,
    ok: true,
    dof_before: 0,
    dof_after: 1,
  });
  render(<Panel />);
  fireEvent.change(screen.getByLabelText(/ specification$/), {
    target: { value: "Calculated" },
  });
  await screen.findByText("Degrees of Freedom 0 → 1");
  fireEvent.change(screen.getByLabelText("Max"), {
    target: { value: "350" },
  });
  expect(screen.getByText("Commit").hasAttribute("disabled")).toBe(true);
  fireEvent.click(screen.getByText("Discard"));
  expect(screen.queryByText("Commit")).toBeNull();
});
it("renders symbolic, truncated and plain equations with shadow prices", async () => {
  const Panel = panels["Equations"];
  vi.spyOn(api, "inspect").mockResolvedValue({
    total: 3,
    projection: {
      ...model,
      equations: [
        {
          active: true,
          name: "eq",
          latex: "x^2=1",
          dual: 5,
          units: "mol",
          residual: -0.01,
        },
        {
          active: true,
          name: "large",
          latex_truncated: true,
          latex: "Too large",
        },
        { active: true, name: "fallback", latex: "\\unknowncommand" },
      ],
    },
  });
  const { container } = render(<Panel />);
  await screen.findByText(/Shadow Price 5.*mol/);
  expect(container.querySelectorAll(".katex")).toHaveLength(1);
  expect(screen.getByText(/Equation too long to display/)).toBeTruthy();
  expect(screen.queryByText("\\unknowncommand")).toBeNull();
  fireEvent.click(screen.getByLabelText("Show technical paths"));
  expect(container.querySelectorAll(".katex")).toHaveLength(1);

  expect(screen.getByText("Too large")).toBeTruthy();
  expect(screen.getByText("\\unknowncommand")).toBeTruthy();
  expect(screen.getByText(/1.000e-2/)).toBeTruthy();
});
it("shows both DM imbalances at zero DOF and preserves exclusions", () => {
  setStudio({
    diagnostics: {
      dof: 0,
      dm: {
        underconstrained: [{ variables: ["fs.H.x"] }],
        overconstrained: [{ equations: ["fs.M.c"] }],
      },
      known_benign: [{ code: "B", message: "Harmless", reason: "boundary" }],
      unsupported: [{ name: "box", reason: "external", type_id: "Grey" }],
    },
  });
  render(<panels.Diagnostics />);
  for (const text of [
    /Degrees of Freedom 0/,
    /Underspecified Equipment · 1/,
    /Overspecified Equipment · 1/,
    /Expected Vapor-Only Notes · 1/,
    /Harmless/,
    /Box \(Grey\)/,
  ])
    expect(screen.getByText(text)).toBeTruthy();
});
it("retains restoration rows and exact zeros without a canvas", () => {
  setStudio({
    iterations: [
      { iter: 4, obj: 5, inf_pr: 0, inf_du: 0.2, restoration: true },
    ],
  });
  render(<panels.Solver />);
  expect(screen.getByText(/4r 5 0 0.2/)).toBeTruthy();
});
it("loads only converged points into a detached preview", async () => {
  const Panel = panels["Optimization"];
  const snapshot = { ...model, rev: 1, topology: { units: { H: {} } } };
  const fetch = vi
    .fn()
    .mockResolvedValue({ ok: true, json: async () => snapshot });
  vi.stubGlobal("fetch", fetch);
  vi.spyOn(api, "solve").mockResolvedValue({
    job_id: "a",
    status: "converged",
    run: {
      ...model,
      actor: "ui",
      job_id: "a",
      started_at: "",
      finished_at: "",
      mode: "optimize",
      status: "converged",
      pareto: [
        { epsilon: 1, status: "converged", objective: 42, snapshot: "first" },
        { epsilon: 2, status: "infeasible" },
      ],
    },
  });
  setStudio({
    projection: {
      ...model,
      topology: {
        optimization: { studies: [{ name: "demo", values: [1, 2] }] },
      },
    },
  });
  render(<Panel />);
  fireEvent.click(screen.getByText("Run sweep"));
  fireEvent.click(await screen.findByRole("img", { name: /Infeasible/ }));
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: /ε 1/ }));
  await waitFor(() =>
    expect(useStudioStore.getState().paretoPreviewSnapshot).toEqual(snapshot),
  );
  expect(useStudioStore.getState().paretoPreviewSnapshot).not.toBe(snapshot);
  expect(useStudioStore.getState().rev).toBe(4);
  expect(fetch.mock.calls[0][0]).toContain("/first/model");
});
it("writes the selected MCP config", async () => {
  const Panel = panels["Connect AI"];
  const connect = vi
    .spyOn(api, "connect")
    .mockResolvedValue({ url: "http://127.0.0.1:8765/mcp" });
  render(<Panel />);
  await screen.findByText("http://127.0.0.1:8765/mcp");
  fireEvent.click(screen.getByText("Configure Cursor"));
  await screen.findByText("Cursor configured");
  expect(connect).toHaveBeenLastCalledWith({ client: "cursor" });
});
it("decodes SSE tool calls and assistant deltas", async () => {
  const events = [
    { type: "tool_call", name: "run_diagnostics", arguments: {}, call_id: "a" },
    { type: "tool_result", call_id: "a", result: { dof: 0 } },
    { type: "delta", text: "All " },
    { type: "delta", text: "square" },
    { type: "done", tool_calls: 1 },
  ];
  const fetch = vi
    .fn()
    .mockResolvedValue(
      new Response(
        events.map((e) => "data: " + JSON.stringify(e) + "\r\n\r\n").join(""),
      ),
    );
  vi.stubGlobal("fetch", fetch);
  render(<panels.Chat />);
  fireEvent.change(screen.getByLabelText("Message"), {
    target: { value: "Check DOF" },
  });
  fireEvent.click(screen.getByText("Send"));
  await screen.findByText(/All square/);
  expect(screen.getByText("Run Diagnostics")).toBeTruthy();
  expect(screen.getByText("Degrees of Freedom · 0")).toBeTruthy();
  expect(fetch.mock.calls[0][0]).toBe("/api/chat");
});

it("jumps from an inspected code component to a numbered read-only source line", async () => {
  const Files = panels["Project Files"];
  const Panel = panels["Equations"];
  vi.spyOn(api, "inspect").mockResolvedValue({
    total: 1,
    projection: {
      ...model,
      equations: [
        {
          active: true,
          name: "eq",
          origin: "code",
          source: "custom/reactor.py:2",
        },
      ],
    },
  });
  vi.spyOn(api, "files").mockResolvedValue({ files: ["custom/reactor.py"] });
  const fetch = vi.fn().mockResolvedValue(new Response("first\nconstraint\n"));
  vi.stubGlobal("fetch", fetch);
  render(<Panel />);
  fireEvent.click(screen.getByLabelText("Show technical paths"));
  fireEvent.click(await screen.findByText("View Custom Model"));
  expect(useStudioStore.getState().leftRailTab).toBe("Project Files");
  render(<Files />);
  const line = await screen.findByText("constraint");
  expect(line.className).toBe("highlight");
  expect(line.textContent).toBe("2constraint");
  expect(fetch.mock.calls[0][0]).toBe("/api/files?path=custom%2Freactor.py");
});
it("labels a binding inequality using the inspected body and bound", () => {
  const Panel = panels["Optimization"];
  setStudio({
    projection: {
      ...model,
      topology: { equation_bodies: { limit: 0.250000001 } },
      equations: [
        { active: true, name: "limit", ub: 0.25, dual: -2, units: "mol/s" },
      ],
    },
  });
  render(<Panel />);
  expect(screen.getByText("Active bound")).toBeTruthy();
  expect(screen.getByText(/Shadow Price -2/)).toBeTruthy();
});
it("converts displayed pressure and bounds only when edited", async () => {
  const Panel = panels.Specifications;
  const target = "fs.H.pressure";
  setStudio({
    projection: {
      ...model,
      variables: [
        {
          name: target,
          value: 800000,
          units: "kg/m/s**2",
          lb: 20000,
          ub: 2000000,
          fixed: true,
        },
        { name: "fs.gas.PR_kappa", fixed: true, value: 1 },
      ],
    },
  });
  const patch = vi
    .spyOn(api, "patch")
    .mockResolvedValue({ ...model, dry_run: true, ok: true });
  render(<Panel />);
  expect(screen.getAllByLabelText("Value")).toHaveLength(1);
  expect(screen.getByDisplayValue("8.0")).toBeTruthy();
  fireEvent.change(screen.getByLabelText(/Pressure unit/), {
    target: { value: "kPa" },
  });
  expect(screen.getByDisplayValue("800")).toBeTruthy();
  expect(patch).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("Min"), { target: { value: "30" } });
  fireEvent.change(screen.getByLabelText("Value"), {
    target: { value: "750" },
  });
  await waitFor(() =>
    expect(patch).toHaveBeenCalledWith({
      expected_rev: 4,
      dry_run: true,
      ops: [
        { op: "set_bounds", target, lb: 30000, ub: 2000000 },
        { op: "set_spec", target, value: 750000, fixed: true },
      ],
    }),
  );
  fireEvent.click(screen.getByLabelText("Show advanced / internal variables"));
  expect(screen.getAllByLabelText("Value")).toHaveLength(2);
  expect(screen.queryByText("fs.gas.PR_kappa")).toBeNull();
  fireEvent.click(screen.getByLabelText("Show technical paths"));
  expect(screen.getByText("fs.gas.PR_kappa")).toBeTruthy();
});

const temperature = "fs.H.temperature";
const balance = "fs.R.energy_balance";
const inspected = {
  ...model,
  variables: [
    {
      name: temperature,
      value: 300,
      units: "K",
      fixed: true,
      unit: "H",
      scaling_factor: 1.1092531669091303,
      equations: [balance],
    },
  ],
  equations: [
    {
      name: balance,
      active: true,
      variables: [
        temperature,
        ...Array.from({ length: 12 }, (_, i) => "fs.H.flow_mol[" + i + "]"),
      ],
    },
  ],
};
it("follows references in both directions across equipment and clears focus", async () => {
  setStudio({ selectedUnitId: "R" });
  const inspect = vi
    .spyOn(api, "inspect")
    .mockResolvedValue({ total: 1, projection: inspected });
  const { rerender, container } = render(<panels.Equations />);
  fireEvent.click(await screen.findByText("+1 more"));
  expect(container.querySelectorAll(".inspection-links button")).toHaveLength(
    13,
  );
  expect(container.textContent).not.toContain("fs.");
  fireEvent.click(screen.getByRole("button", { name: /Temperature/ }));
  expect(useStudioStore.getState()).toMatchObject({
    activeResultSection: "Variables",
    variableFocus: temperature,
  });
  rerender(<panels.Variables />);
  await screen.findByText("Used in 1 equation");
  expect(container.querySelector("details")?.open).toBe(true);
  expect(inspect).toHaveBeenLastCalledWith(
    expect.objectContaining({
      target: "variables",
      filters: { names: [temperature] },
    }),
  );
  expect(container.textContent).not.toContain("fs.");
  fireEvent.click(screen.getByRole("button", { name: /Energy Balance/i }));
  expect(useStudioStore.getState()).toMatchObject({
    activeResultSection: "Equations",
    equationFocus: balance,
    variableFocus: null,
  });
  rerender(<panels.Equations />);
  await screen.findByText("+1 more");
  expect(inspect).toHaveBeenLastCalledWith(
    expect.objectContaining({
      target: "equations",
      filters: { names: [balance] },
    }),
  );
  fireEvent.click(screen.getByText("Show All"));
  expect(useStudioStore.getState().equationFocus).toBeNull();
  expect(inspect).toHaveBeenLastCalledWith(
    expect.objectContaining({ filters: { unit: "R" } }),
  );
  fireEvent.click(await screen.findByRole("button", { name: /Temperature/ }));
  rerender(<panels.Variables />);
  fireEvent.click(screen.getByText("Show All"));
  expect(useStudioStore.getState().variableFocus).toBeNull();
  await screen.findByText("Used in 1 equation");
});
it("combines status or residual order with search and resets pagination", async () => {
  const inspect = vi
    .spyOn(api, "inspect")
    .mockResolvedValue({ total: 21, projection: inspected });
  const { rerender } = render(<panels.Variables />);
  await screen.findByText("Used in 1 equation");
  fireEvent.click(screen.getByText("Next"));
  expect(inspect).toHaveBeenLastCalledWith(
    expect.objectContaining({ offset: 15 }),
  );
  for (const [name, filters] of [
    ["Specified", { fixed: true }],
    ["Calculated", { fixed: false }],
    ["At a Limit", { at_bound: true }],
    ["All", {}],
  ] as const) {
    fireEvent.click(screen.getByRole("button", { name }));
    expect(inspect).toHaveBeenLastCalledWith(
      expect.objectContaining({ filters, offset: 0 }),
    );
  }
  rerender(<panels.Equations />);
  fireEvent.change(screen.getByRole("searchbox"), {
    target: { value: "balance" },
  });
  fireEvent.click(screen.getByLabelText("Largest Residuals First"));
  expect(inspect).toHaveBeenLastCalledWith(
    expect.objectContaining({
      filters: { query: "balance", sort: "residual" },
    }),
  );
  await screen.findByText("+1 more");
});
it("keeps the filtered page and expanded variable after specifying a value", async () => {
  const inspect = vi
    .spyOn(api, "inspect")
    .mockResolvedValue({ total: 21, projection: inspected });
  vi.spyOn(api, "patch").mockResolvedValue({
    ...model,
    ok: true,
    rev: 5,
    dry_run: false,
  });
  vi.spyOn(api, "model").mockResolvedValue({ ...model, rev: 5 });
  render(<panels.Variables />);
  fireEvent.change(screen.getByLabelText("Search variables"), {
    target: { value: "temp" },
  });
  fireEvent.click(screen.getByText("Specified"));
  await screen.findByText("Used in 1 equation");
  fireEvent.click(screen.getByText("Next"));
  fireEvent.click(screen.getByLabelText("Show technical paths"));
  const row = (await screen.findByText(temperature)).closest("details")!;
  fireEvent.click(row.querySelector("summary")!);
  expect(screen.getByText("1.1093")).toBeTruthy();
  expect(screen.getByDisplayValue("1.1092531669091303")).toBeTruthy();
  inspect.mockResolvedValue({
    total: 21,
    projection: {
      ...inspected,
      rev: 5,
      variables: [{ ...inspected.variables[0], value: 310 }],
    },
  });
  fireEvent.change(screen.getByLabelText("Value"), {
    target: { value: "310" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Specify Value" }));
  await screen.findAllByText(/310 K/);
  expect(inspect).toHaveBeenLastCalledWith(
    expect.objectContaining({
      filters: { query: "temp", fixed: true },
      offset: 15,
    }),
  );
  expect(screen.getByDisplayValue("temp")).toBeTruthy();
  expect(
    screen
      .getByText("Specified", { selector: "button" })
      .getAttribute("aria-pressed"),
  ).toBe("true");
  expect(screen.getByText(temperature).closest("details")?.open).toBe(true);
});

it.each([
  [
    "Specify Value",
    {
      op: "set_spec",
      target: temperature,
      value: 310,
      fixed: true,
    },
  ],
  ["Release to Calculated", { op: "unfix_spec", target: temperature }],
  ["Apply Limits", { op: "set_bounds", target: temperature, lb: 220, ub: 400 }],
  ["Apply Scale", { op: "scale_spec", target: temperature, factor: 0.01 }],
] as const)("sends a single model-unit edit for %s", async (name, op) => {
  setStudio({ variableFocus: temperature });
  vi.spyOn(api, "inspect").mockResolvedValue({
    total: 1,
    projection: inspected,
  });
  const patch = vi
    .spyOn(api, "patch")
    .mockResolvedValue({ ...model, ok: true, rev: 5, dry_run: false });
  vi.spyOn(api, "model").mockResolvedValue({ ...model, rev: 5 });
  render(<panels.Variables />);
  await screen.findByText("Used in 1 equation");
  for (const [label, value] of Object.entries({
    Value: "310",
    "Lower limit": "220",
    "Upper limit": "400",
    "Scale factor": "0.01",
  })) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  }
  fireEvent.click(screen.getByRole("button", { name }));
  expect(patch).toHaveBeenCalledExactlyOnceWith({ expected_rev: 4, ops: [op] });
  await waitFor(() => expect(useStudioStore.getState().rev).toBe(5));
});

it("keeps preview edits disabled and uses the snapshot for equipment navigation", () => {
  setStudio({ paretoPreviewSnapshot: inspected, variableFocus: temperature });
  const inspect = vi.spyOn(api, "inspect");
  render(<panels.Variables />);
  expect(inspect).not.toHaveBeenCalled();
  for (const name of [
    "Specify Value",
    "Release to Calculated",
    "Apply Limits",
    "Apply Scale",
  ]) {
    expect(screen.getByRole("button", { name }).matches(":disabled")).toBe(
      true,
    );
  }
  fireEvent.click(
    screen
      .getByText("Owning equipment")
      .nextElementSibling!.querySelector("button")!,
  );
  expect(useStudioStore.getState()).toMatchObject({
    selectedUnitId: "H",
    activeCenterTab: "Flowsheet",
  });
});

it("persists spec drafts across equipment switches and shows cross-unit count in sticky commit bar", async () => {
  const Panel = panels.Specifications;
  const twoUnits: ModelProjection = {
    rev: 4,
    state_seq: 2,
    dof: 0,
    struct_hash: "abc",
    variables: [
      { name: "fs.H101.temperature", value: 300, units: "K", fixed: true },
      { name: "fs.R101.temperature", value: 600, units: "K", fixed: true },
    ],
  };
  setStudio({
    ...initialState,
    projection: twoUnits,
    rev: 4,
    stateSeq: 2,
    selectedUnitId: "H101",
    unitSystem: "SI",
  });
  vi.spyOn(api, "patch").mockResolvedValue({
    ...twoUnits,
    dry_run: true,
    ok: true,
    dof_before: 0,
    dof_after: 0,
  });
  render(<Panel />);
  fireEvent.change(screen.getByLabelText("Value"), {
    target: { value: "325" },
  });
  expect(screen.getByText(/1 uncommitted edit/)).toBeTruthy();

  act(() => setStudio({ selectedUnitId: "R101" }));
  await screen.findByText(/1 uncommitted edit · 1 on other equipment/);
  fireEvent.change(screen.getByLabelText("Value"), {
    target: { value: "620" },
  });
  expect(
    screen.getByText(/2 uncommitted edits · 1 on other equipment/),
  ).toBeTruthy();

  act(() => setStudio({ selectedUnitId: "H101" }));
  expect((screen.getByLabelText("Value") as HTMLInputElement).value).toBe(
    "325",
  );
  expect(
    screen.getByText(/2 uncommitted edits · 1 on other equipment/),
  ).toBeTruthy();
});

it("persists per-row display unit across rev changes and clears on unit system change", () => {
  const Panel = panels.Specifications;
  const pressureModel: ModelProjection = {
    rev: 4,
    state_seq: 2,
    dof: 0,
    struct_hash: "abc",
    variables: [
      {
        name: "fs.H101.pressure",
        value: 800000,
        units: "Pa",
        fixed: true,
      },
    ],
  };
  setStudio({
    ...initialState,
    projection: pressureModel,
    rev: 4,
    stateSeq: 2,
    selectedUnitId: "H101",
    unitSystem: "Metric",
  });
  render(<Panel />);
  expect(screen.getByDisplayValue("8.0")).toBeTruthy();
  fireEvent.change(screen.getByLabelText(/Pressure unit/), {
    target: { value: "kPa" },
  });
  expect(screen.getByDisplayValue("800")).toBeTruthy();

  act(() =>
    setStudio({
      rev: 5,
      stateSeq: 3,
      projection: {
        ...pressureModel,
        rev: 5,
        state_seq: 3,
        variables: [
          {
            name: "fs.H101.pressure",
            value: 900000,
            units: "Pa",
            fixed: true,
          },
        ],
      },
    }),
  );
  expect(
    (screen.getByLabelText(/Pressure unit/) as HTMLSelectElement).value,
  ).toBe("kPa");
  expect(screen.getByDisplayValue("900")).toBeTruthy();

  act(() => setUnitSystem("SI"));
  expect(useStudioStore.getState().displayUnits).toEqual({});
  expect(
    (screen.getByLabelText(/Pressure unit/) as HTMLSelectElement).value,
  ).toBe("Pa");
});

it("warns inline with aria-invalid on out-of-bounds values without blocking commit", async () => {
  const Panel = panels.Specifications;
  const bounded: ModelProjection = {
    rev: 4,
    state_seq: 2,
    dof: 0,
    struct_hash: "abc",
    variables: [
      {
        name: "fs.H101.area",
        value: 50,
        lb: 0,
        ub: 180,
        fixed: true,
      },
    ],
  };
  setStudio({
    ...initialState,
    projection: bounded,
    rev: 4,
    stateSeq: 2,
    selectedUnitId: "H101",
    unitSystem: "SI",
  });
  vi.spyOn(api, "patch").mockResolvedValue({
    ...bounded,
    dry_run: true,
    ok: true,
    dof_before: 0,
    dof_after: 0,
  });
  render(<Panel />);

  const limitsToggle = screen.getByRole("button", { name: /limits$/ });
  expect(limitsToggle.textContent).toBe("0–180");
  expect(limitsToggle.getAttribute("aria-expanded")).toBe("false");
  fireEvent.click(limitsToggle);
  expect(limitsToggle.getAttribute("aria-expanded")).toBe("true");

  const valueInput = screen.getByLabelText("Value");
  fireEvent.change(valueInput, { target: { value: "-5" } });
  expect(valueInput.getAttribute("aria-invalid")).toBe("true");
  expect(screen.getByText("Below minimum 0")).toBeTruthy();
  await screen.findByText("Degrees of Freedom 0 → 0");
  expect(screen.getByText("Commit").hasAttribute("disabled")).toBe(false);

  fireEvent.change(valueInput, { target: { value: "210" } });
  expect(valueInput.getAttribute("aria-invalid")).toBe("true");
  expect(screen.getByText("Above maximum 180")).toBeTruthy();

  fireEvent.change(valueInput, { target: { value: "100" } });
  expect(valueInput.getAttribute("aria-invalid")).toBeNull();
  expect(screen.queryByText(/Below minimum|Above maximum/)).toBeNull();
});

it("commits on Enter after dry-run and reverts a field draft on Escape", async () => {
  const Panel = panels.Specifications;
  const patchSpy = vi
    .spyOn(api, "patch")
    .mockResolvedValueOnce({
      ...model,
      dry_run: true,
      ok: true,
      dof_before: 0,
      dof_after: 0,
    })
    .mockResolvedValueOnce({ ...model, rev: 5, dry_run: false, ok: true });
  vi.spyOn(api, "model").mockResolvedValue({
    ...model,
    rev: 5,
    variables: [{ name: "fs.H.T", value: 320, fixed: true }],
  });
  setStudio({ ...initialState, projection: model, rev: 4, stateSeq: 2 });
  render(<Panel />);

  const valueInput = screen.getByLabelText("Value") as HTMLInputElement;
  fireEvent.change(valueInput, { target: { value: "310" } });
  expect(screen.getByText("Commit")).toBeTruthy();

  fireEvent.keyDown(valueInput, { key: "Escape" });
  expect(valueInput.value).toBe("300");
  expect(screen.queryByText("Commit")).toBeNull();
  expect(useStudioStore.getState().specDrafts).toEqual({});

  fireEvent.change(valueInput, { target: { value: "320" } });
  fireEvent.keyDown(valueInput, { key: "Enter" });
  await waitFor(() => expect(useStudioStore.getState().rev).toBe(5));
  expect(patchSpy).toHaveBeenNthCalledWith(1, {
    expected_rev: 4,
    dry_run: true,
    ops: [{ op: "set_spec", target: "fs.H.T", value: 320, fixed: true }],
  });
  expect(patchSpy).toHaveBeenNthCalledWith(2, {
    expected_rev: 4,
    ops: [{ op: "set_spec", target: "fs.H.T", value: 320, fixed: true }],
  });
  expect(useStudioStore.getState().specDrafts).toEqual({});
});

it("displays VariableInspector values in active unitSystem with model-unit readout and stale notice", async () => {
  setStudio({
    ...initialState,
    projection: model,
    rev: 5,
    resultsRev: 4,
    unitSystem: "Metric",
    variableFocus: temperature,
  });
  vi.spyOn(api, "inspect").mockResolvedValue({
    total: 1,
    projection: {
      ...inspected,
      rev: 5,
      variables: [
        {
          ...inspected.variables[0],
          value: 310,
          lb: 273.15,
          ub: 373.15,
        },
      ],
    },
  });
  const { container } = render(<panels.Variables />);
  await screen.findByText("Used in 1 equation");
  expect(
    screen.getByText("Results out of date — edited since last solve"),
  ).toBeTruthy();
  expect(screen.getAllByText(/36\.85 °C · 310 K/).length).toBeGreaterThan(0);
  expect(container.querySelector("details.entry.focused")).toBeTruthy();

  act(() => setStudio({ unitSystem: "SI" }));
  expect(screen.queryByText(/36\.85 °C/)).toBeNull();
  expect(screen.getAllByText("310 K").length).toBeGreaterThan(0);
});

it("sanitizes rejected 422 dry-run errors in SpecFlipPanel Commit bar without status codes or JSON", async () => {
  const Panel = panels.Specifications;
  vi.spyOn(api, "patch").mockRejectedValue(
    new Error(
      `422 {"detail":[{"type":"value_error","loc":["body","ops",0],"msg":"Value error, Lower bound exceeds upper bound","input":{"lb":500,"ub":100}}]}`,
    ),
  );
  render(<Panel />);
  fireEvent.change(screen.getByLabelText("Min"), { target: { value: "500" } });
  fireEvent.change(screen.getByLabelText("Max"), { target: { value: "100" } });
  const msg = await screen.findByText("Lower bound exceeds upper bound");
  expect(msg.textContent).not.toMatch(/422|409|[{}]/);
  expect(screen.getByText("Commit").hasAttribute("disabled")).toBe(true);
});

it("keeps calculated variable live after a solve when only Max is drafted and commits only set_bounds", async () => {
  const Panel = panels.Specifications;
  const target = "fs.H101.heat_duty[0]";
  const beforeSolve: ModelProjection = {
    rev: 4,
    state_seq: 2,
    dof: 0,
    struct_hash: "abc",
    variables: [{ name: target, value: 0, fixed: false, units: "W" }],
  };
  const afterSolve: ModelProjection = {
    ...beforeSolve,
    rev: 5,
    state_seq: 3,
    variables: [{ name: target, value: 512345, fixed: false, units: "W" }],
  };
  setStudio({
    ...initialState,
    projection: beforeSolve,
    rev: 4,
    stateSeq: 2,
    selectedUnitId: "H101",
    unitSystem: "SI",
  });
  const patchSpy = vi
    .spyOn(api, "patch")
    .mockImplementation(async (req) => ({
      ...afterSolve,
      rev: req.dry_run ? req.expected_rev : req.expected_rev + 1,
      dry_run: !!req.dry_run,
      ok: true,
      dof_before: 0,
      dof_after: 0,
    }));
  vi.spyOn(api, "model").mockResolvedValue({ ...afterSolve, rev: 6, state_seq: 4 });

  render(<Panel />);
  fireEvent.change(screen.getByLabelText("Max"), { target: { value: "600000" } });
  await screen.findByText("Degrees of Freedom 0 → 0");

  act(() =>
    setStudio({
      rev: 5,
      stateSeq: 3,
      projection: afterSolve,
    }),
  );

  expect((screen.getByLabelText("Value") as HTMLInputElement).value).toBe(
    "512345",
  );
  await waitFor(() =>
    expect(patchSpy).toHaveBeenLastCalledWith({
      expected_rev: 5,
      dry_run: true,
      ops: [{ op: "set_bounds", target, lb: null, ub: 600000 }],
    }),
  );

  fireEvent.click(screen.getByText("Commit"));
  await waitFor(() =>
    expect(patchSpy).toHaveBeenLastCalledWith({
      expected_rev: 5,
      ops: [{ op: "set_bounds", target, lb: null, ub: 600000 }],
    }),
  );
  const committedOps = patchSpy.mock.lastCall?.[0].ops ?? [];
  expect(committedOps.some((o) => o.op === "set_spec")).toBe(false);
});

it("renders static unit text for single-option units and formats negative bounds with 'to'", () => {
  const Panel = panels.Specifications;
  const polishModel: ModelProjection = {
    rev: 4,
    state_seq: 2,
    dof: 0,
    struct_hash: "abc",
    variables: [
      {
        name: "fs.F101.vapor_frac",
        value: 0.5,
        units: "dimensionless",
        fixed: false,
      },
      {
        name: "fs.F101.deltaP[0]",
        value: -200000,
        units: "Pa",
        lb: -350000,
        ub: -50000,
        fixed: true,
      },
    ],
  };
  setStudio({
    ...initialState,
    projection: polishModel,
    rev: 4,
    stateSeq: 2,
    selectedUnitId: "F101",
    unitSystem: "Metric",
  });
  render(<Panel />);

  const staticUnit = screen.getByLabelText("Vapor Fraction unit");
  expect(staticUnit.tagName).toBe("SPAN");
  expect(staticUnit.className).toContain("spec-unit-static");
  expect(staticUnit.textContent).toBe("—");

  const pressureUnit = screen.getByLabelText("Pressure Drop unit");
  expect(pressureUnit.tagName).toBe("SELECT");

  const deltaPLimits = screen.getByRole("button", {
    name: "Pressure Drop limits",
  });
  expect(deltaPLimits.textContent).toBe("-3.5 to -0.5");
});
