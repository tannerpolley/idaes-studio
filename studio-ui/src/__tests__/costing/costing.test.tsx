import { afterEach, beforeEach, it, expect, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { CenterWorkspace } from "../../shell/CenterWorkspace";
import { LeftRail } from "../../shell/LeftRail";
import { initialState, setStudio } from "../../state/studioStore";
import { costing, type Tornado } from "../../api/costing";
import { EconomicsPanel } from "../../panels/costing/EconomicsPanel";
import { Results, StudyResults } from "../../panels/costing/Results";
import { targetLabel } from "../../panels/costing/common";
import { amount, data, draft, evaluation, study, monte } from "./fixtures";
const banned =
  /\b(MCP|JSON|API|schema|endpoint|patch|op|a0\d|Traceback)\b|fs\.|m\.dual|properties\[0|T_FEED|TOL_BOT|idaes\.models|StoichiometricReactor|GenericParameterBlock|_unit\b|BENZ\.inlet/;
const response = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status });
const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => {
  setStudio({ ...initialState, rev: 7 });
  vi.stubGlobal("fetch", fetchMock);
  sessionStorage.setItem("studio.token", "test-token");
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  fetchMock.mockReset();
  sessionStorage.clear();
});
const click = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
async function mount() {
  fetchMock.mockResolvedValueOnce(response(data));
  render(<EconomicsPanel active />);
  await screen.findByText("Saved");
}
it("uses the authenticated routes, normalizes errors and ignores late bodies after abort", async () => {
  const c = new AbortController();
  fetchMock.mockResolvedValueOnce(response(data));
  await costing("packages", undefined, c.signal);
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/costing/packages",
    expect.objectContaining({
      method: "GET",
      headers: expect.objectContaining({ Authorization: "Bearer test-token" }),
    }),
  );
  const error = {
    code: "invalid",
    message: "Check price",
    field: "product.sale_price",
  };
  fetchMock.mockResolvedValueOnce(response({ error }, 422));
  await expect(
    costing("evaluate", { expected_rev: 7, costing: draft }, c.signal),
  ).rejects.toMatchObject({ status: 422, error });
  expect(JSON.parse(String(fetchMock.mock.calls[1][1]?.body))).toEqual({
    expected_rev: 7,
    costing: draft,
  });
  fetchMock.mockResolvedValueOnce(new Response("Traceback", { status: 500 }));
  await expect(costing("packages", undefined, c.signal)).rejects.toMatchObject({
    status: 500,
    error: { field: null },
  });
  fetchMock.mockResolvedValueOnce(response(data));
  const request = costing("packages", undefined, c.signal);
  c.abort();
  await expect(request).rejects.toMatchObject({ name: "AbortError" });
});
it("keeps the canvas and draft through both focusable navigation controls", async () => {
  fetchMock.mockImplementation(async () => response(data));
  render(
    <>
      <CenterWorkspace panels={{}}>
        <div>Canvas</div>
      </CenterWorkspace>
      <LeftRail panels={{}} />
    </>,
  );
  const tab = screen.getByRole("tab", { name: "Economics & TEA" });
  const rail = screen.getByRole("button", { name: "Economics & TEA" });
  expect(rail.getAttribute("aria-pressed")).toBe("false");
  tab.focus();
  expect(document.activeElement).toBe(tab);
  fireEvent.click(tab);
  await screen.findByText("Saved");
  expect(rail.getAttribute("aria-pressed")).toBe("true");
  expect(tab.getAttribute("aria-selected")).toBe("true");
  fireEvent.change(screen.getByLabelText("ISBL"), {
    target: { value: "Heaters only" },
  });
  fireEvent.click(screen.getByRole("tab", { name: "Flowsheet" }));
  expect(screen.getByText("Canvas")).toBeTruthy();
  click("Economics & TEA");
  await waitFor(() => expect(screen.queryByRole("status")).toBeNull());
  expect(screen.getByDisplayValue("Heaters only")).toBeTruthy();
  expect(document.body.textContent).not.toMatch(banned);
});
it("shows empty, loading, unavailable and safe failure states", async () => {
  fetchMock.mockResolvedValueOnce(response({ ...data, costing: null }));
  render(<EconomicsPanel active />);
  expect(screen.getByRole("status").textContent).toContain("Loading");
  await screen.findByText("Create illustrative draft");
  click("Create illustrative draft");
  fireEvent.change(screen.getByLabelText("Costing package"), {
    target: { value: "watertap" },
  });
  expect(screen.getByRole("alert").textContent).toContain("not installed");
  fetchMock.mockResolvedValueOnce(
    response({ error: { message: "Traceback fs.bad" } }, 500),
  );
  click("Reload");
  await screen.findByText(/Economics is unavailable/);
  expect(document.body.textContent).not.toMatch(banned);
});
it("keeps provenance honest, retains a conflicted draft and locks saves in preview", async () => {
  await mount();
  expect(screen.getAllByText("Library default").length).toBeGreaterThan(0);
  fireEvent.change(screen.getByLabelText("Scope source"), {
    target: { value: "Plant survey" },
  });
  click("Confirm Scope source");
  expect(screen.getByText("User-supplied")).toBeTruthy();
  expect(screen.getAllByText("Illustrative").length).toBeGreaterThan(1);
  act(() => setStudio({ staleWhileRunning: true }));
  expect((screen.getByText("Save") as HTMLButtonElement).disabled).toBe(true);
  act(() => setStudio({ staleWhileRunning: false }));
  fetchMock.mockResolvedValueOnce(
    response(
      { error: { code: "busy", message: "conflict", field: null } },
      409,
    ),
  );
  click("Save");
  await screen.findByText(/draft is preserved/);
  expect(fetchMock.mock.calls[1][0]).toBe("/api/costing/save");
  expect(screen.getByDisplayValue("Plant survey")).toBeTruthy();
  fetchMock.mockImplementation(async (path) =>
    response(
      String(path).endsWith("model")
        ? { rev: 8, state_seq: 4 }
        : { ...data, rev: 8, state_seq: 4 },
    ),
  );
  click("Keep draft & reload");
  await waitFor(() =>
    expect((screen.getByText("Save") as HTMLButtonElement).disabled).toBe(
      false,
    ),
  );
  expect(screen.queryByText("Keep draft & reload")).toBeNull();
  expect(screen.getByDisplayValue("Plant survey")).toBeTruthy();
  fetchMock.mockResolvedValueOnce(response({ ...evaluation, rev: 8 }));
  click("Evaluate");
  await screen.findByText(/No sign change/);
  expect(
    JSON.parse(String(fetchMock.mock.calls.at(-1)?.[1]?.body)).expected_rev,
  ).toBe(8);
});
it("evaluates without saving, reports null tiers and clears charts on edit", async () => {
  await mount();
  fetchMock.mockResolvedValueOnce(response(evaluation));
  click("Evaluate");
  await screen.findByText(/No sign change/);
  expect(screen.getByText(/Purchase cost unavailable/)).toBeTruthy();
  expect(
    screen.getByRole("table", { name: /Annual OPEX/ }).textContent,
  ).toContain("USD 2018/year");
  expect(
    screen.getByRole("table", { name: /CAPEX/ }).querySelectorAll(".tea-bar"),
  ).toHaveLength(1);
  expect(fetchMock.mock.calls.map((c) => c[0])).toEqual([
    "/api/costing/packages",
    "/api/costing/evaluate",
  ]);
  fireEvent.change(screen.getByLabelText("ISBL"), {
    target: { value: "Plant" },
  });
  expect(screen.queryByText(/No sign change/)).toBeNull();
});
it("shows process solve count, sends absolute scenarios and draws separate line segments", async () => {
  await mount();
  fireEvent.change(screen.getByLabelText("Driver"), {
    target: { value: data.targets[1].target },
  });
  expect(screen.getByText(/11 cases plus base/)).toBeTruthy();
  click("Illustrative defaults · ±10%");
  fetchMock.mockResolvedValueOnce(response(study));
  click("Run Sensitivity");
  const chart = await screen.findByRole("img", { name: "Sensitivity curve" });
  expect(chart.querySelectorAll("line")).toHaveLength(2);
  expect(chart.querySelectorAll("circle")).toHaveLength(4);
  const body = JSON.parse(String(fetchMock.mock.calls[1][1]?.body));
  expect(body.values).toHaveLength(11);
  expect(body.values[0]).toBeCloseTo(0.027);
  expect(body.values[10]).toBeCloseTo(0.033);
  expect(body.driver.path).toBe("finance.fixed_om_fraction");
});
it("sorts tornado spans with missing swings last", () => {
  const t: Tornado = {
    ...study,
    rows: [
      { driver_index: 0, low_index: 0, high_index: 2, swing: null },
      { driver_index: 1, low_index: 0, high_index: 1, swing: 1 },
      { driver_index: 2, low_index: 0, high_index: 4, swing: 4 },
    ],
  };
  render(<StudyResults study={t} labels={["Missing", "Small", "Large"]} />);
  expect(screen.getByText("Swing (USD 2018/mol)")).toBeTruthy();
  expect(
    within(screen.getByRole("table", { name: /Tornado/ }))
      .getAllByRole("rowheader")
      .map((x) => x.textContent),
  ).toEqual(["Large", "Small", "Missing"]);
});
it("retains seed, quantiles, exact counts and failed draws on a narrow workspace", async () => {
  vi.stubGlobal("innerWidth", 390);
  await mount();
  click("Monte Carlo");
  fetchMock.mockResolvedValueOnce(response(monte));
  click("Run Monte Carlo");
  const chart = await screen.findByRole("img", { name: /Histogram/ });
  expect(JSON.parse(String(fetchMock.mock.calls[1][1]?.body))).toMatchObject({
    seed: 42,
    bins: 20,
    samples: 1000,
    inputs: [{ distribution: { kind: "triangular", mode: 0.03 } }],
  });
  expect(chart.querySelectorAll("rect")).toHaveLength(2);
  expect(chart.querySelectorAll("line")).toHaveLength(3);
  expect(
    screen.getByText(/4 successful · 1 failed · 0 undefined · 0 not run/),
  ).toBeTruthy();
  expect(screen.getByText(/P50 3 USD 2018\/mol/).textContent).toMatch(
    /Mean 3 USD 2018\/mol · Std .* USD 2018\/mol/,
  );
  expect(screen.getByText("From (USD 2018/mol)")).toBeTruthy();
  expect(screen.getByText("To (USD 2018/mol)")).toBeTruthy();
  expect(chart.textContent).toContain("5 USD 2018/mol");
  expect(screen.getByText("MPSP · USD 2018/mol")).toBeTruthy();
  for (const label of ["Samples", "Seed", "Bins"])
    expect(screen.getByLabelText(label).getAttribute("step")).toBe("1");
  expect(screen.getByRole("alert").textContent).toContain(
    "Partial distribution",
  );
  fireEvent.click(screen.getByText(/Inspect unsuccessful/));
  expect(screen.getByText(/Pressure limit exceeded/)).toBeTruthy();
  expect(document.body.textContent).not.toMatch(banned);
});
it("saves only explicitly and refreshes the model and package revision", async () => {
  await mount();
  const updated = { ...draft, scope: { ...draft.scope, isbl: "New boundary" } };
  fireEvent.change(screen.getByLabelText("ISBL"), {
    target: { value: updated.scope.isbl },
  });
  const next = { ...data, costing: updated, rev: 8, state_seq: 4 };
  fetchMock.mockImplementation(async (path) =>
    response(String(path).endsWith("model") ? { rev: 8, state_seq: 4 } : next),
  );
  click("Save");
  await screen.findByText("Saved");
  await waitFor(() =>
    expect(
      fetchMock.mock.calls.filter(([url]) => url === "/api/costing/packages")
        .length,
    ).toBeGreaterThan(1),
  );
  expect(JSON.parse(String(fetchMock.mock.calls[1][1]?.body))).toEqual({
    expected_rev: 7,
    costing: updated,
  });
  expect(screen.getByDisplayValue("New boundary")).toBeTruthy();
});
it("drops a stale evaluation after revision change even if transport ignores cancellation", async () => {
  await mount();
  let finish!: (r: Response) => void;
  fetchMock
    .mockImplementationOnce(() => new Promise((resolve) => (finish = resolve)))
    .mockResolvedValueOnce(response({ ...data, rev: 8 }));
  click("Evaluate");
  act(() => setStudio({ rev: 8 }));
  await waitFor(() => expect(screen.queryByRole("status")).toBeNull());
  await act(async () => finish(response(evaluation)));
  expect(screen.queryByText(/No sign change/)).toBeNull();
  expect(fetchMock.mock.calls[1][1]?.signal?.aborted).toBe(true);
});
it("sends bounded tornado factors without adding process sweeps", async () => {
  await mount();
  click("Tornado");
  fetchMock.mockResolvedValueOnce(response({ ...study, rows: [] }));
  click("Run Tornado");
  await screen.findByText(/Tornado · baseline/);
  const [path, init] = fetchMock.mock.calls[1];
  expect(path).toBe("/api/costing/tornado");
  const body = JSON.parse(String(init?.body));
  expect(body.factors).toContainEqual({
    driver: { kind: "assumption", path: "finance.operating_hours" },
    low: 7200,
    high: 8760,
  });
  expect(
    body.factors.every(
      (f: { driver: { kind: string } }) => f.driver.kind === "assumption",
    ),
  ).toBe(true);
});

it("omits cleared sources and identifies equipment and component flows", async () => {
  await mount();
  expect(screen.getByLabelText("Reactor Preheater")).toBeTruthy();
  expect(screen.getByLabelText("Product flow").textContent).toMatch(
    /Benzene Product · .*Benzene.*mol\/s/,
  );
  expect(screen.getByLabelText("Driver").textContent).toContain("Toluene Feed");
  const field = screen.getByLabelText("WACC source");
  fireEvent.change(field, { target: { value: "Survey" } });
  fireEvent.click(screen.getByLabelText("Confirm WACC source"));
  fireEvent.change(field, { target: { value: "" } });
  fetchMock.mockResolvedValueOnce(response(evaluation));
  click("Evaluate");
  await screen.findByText(/No sign change/);
  expect(
    JSON.parse(String(fetchMock.mock.calls[1][1]?.body)).costing.finance
      .discount_rate,
  ).toEqual({ value: 0.08, provenance: "illustrative" });
});
it("compares target-year installations once per item", () => {
  const row = evaluation.equipment[0];
  render(
    <Results
      result={{
        ...evaluation,
        costing: { ...draft, basis: { ...draft.basis, target_year: 2022 } },
        equipment: [
          { ...row, native: amount(80), installed: amount(100, "USD_2022") },
          {
            ...row,
            unit_id: null,
            label: "Plant additions",
            basis: "plant_addition",
            native: amount(160),
            installed: amount(200, "USD_2022"),
          },
        ],
      }}
    />,
  );
  const table = screen.getByRole("table", { name: /CAPEX/ });
  expect(table.querySelectorAll("tbody tr")).toHaveLength(2);
  expect(
    Array.from(
      table.querySelectorAll<HTMLElement>(".tea-bar"),
      (b) => b.style.width,
    ),
  ).toEqual(["50%", "100%"]);
  expect(table.textContent).toContain("80 USD 2018");
  expect(table.textContent).toContain("Reactor Preheater");
});
it("keeps verification collapsed on success and retains failure evidence", () => {
  const result = {
    ...evaluation,
    warnings: ["Unmapped units: H101, T_FEED"],
    diagnostics: [
      {
        ...study.points[2].diagnostic!,
        stage: "costing",
        message:
          "First bound violation: fs.H101.properties[0].temperature = 700, bounds (0, 600)",
      },
    ],
  };
  const { rerender } = render(<Results result={result} />);
  expect(screen.getByText(/First bound/).closest("details")?.open).toBe(false);
  expect(screen.getByText(/Unmapped units/).textContent).toContain(
    "Reactor Preheater, Toluene Feed",
  );
  rerender(<Results result={{ ...result, status: "failed" }} />);
  const failure = screen.getByText(/Costing · First bound/);
  expect(failure.closest("details")).toBeNull();
  expect(failure.textContent).toMatch(/Reactor Preheater.*700, bounds/);
  expect(failure.textContent).not.toMatch(banned);
});
it("centers constant responses with a single tick and separates failed points", () => {
  render(
    <StudyResults
      labels={["WACC"]}
      study={{
        ...study,
        points: study.points.map((p) =>
          p.status === "ok" ? { ...p, result: amount(7) } : p,
        ),
      }}
    />,
  );
  const chart = screen.getByRole("img");
  expect(chart.querySelectorAll('circle[cy="85"]')).toHaveLength(4);
  expect(within(chart).getByText("7").getAttribute("text-anchor")).toBe("end");
  expect(
    Number(within(chart).getByText("×").getAttribute("y")),
  ).toBeGreaterThan(150);
});
it("switches installation choices and registered base index with the package", async () => {
  const next = structuredClone(data);
  next.packages[1].available = true;
  next.packages[1].base_year = 2022;
  next.indices.push({ year: 2022, cepci: 816 });
  fetchMock.mockResolvedValueOnce(response(next));
  render(<EconomicsPanel active />);
  await screen.findByText("Saved");
  const installation = screen.getByLabelText(
    "Installation",
  ) as HTMLSelectElement;
  expect(Array.from(installation.options, (o) => o.text)).toEqual([
    "Lang",
    "TIC",
    "Bare module",
  ]);
  fireEvent.change(screen.getByLabelText("Costing package"), {
    target: { value: "watertap" },
  });
  expect(Array.from(installation.options, (o) => o.text)).toEqual(["Package"]);
  fetchMock.mockResolvedValueOnce(response(evaluation));
  click("Evaluate");
  await screen.findByText(/No sign change/);
  const { costing } = JSON.parse(String(fetchMock.mock.calls[1][1]?.body));
  expect(costing.basis).toMatchObject({
    base_year: 2022,
    cepci_base: { value: 816, provenance: "library_default" },
    target_year: 2018,
  });
  expect(costing.finance.installation).toEqual({
    kind: "package",
    factor: {
      value: 1,
      provenance: "library_default",
      source: "WaterTAP native installation",
    },
  });
});
it("formats non-HDA unit targets without raw codes or backend labels", () => {
  expect(
    targetLabel({
      target: "P1.outlet.flow_vol[0]",
      label: "P1 · outlet flow vol (0)",
      unit_id: "P1",
      units: "m**3/s",
      fixed: false,
      value: 0.1,
      can_sweep: false,
    }),
  ).toBe("Pump 1 · Outlet Volumetric Flow · m³/s");
  expect(
    targetLabel({
      target: "pump.flow_vol",
      label: "pump · flow vol",
      unit_id: "pump",
      units: "m**3/s",
      fixed: false,
      value: 0.1,
      can_sweep: false,
    }),
  ).toBe("Pump · Volumetric Flow · m³/s");
});
it("keeps all three constant percentiles inside the plot", () => {
  render(
    <StudyResults
      labels={["WACC"]}
      study={{
        ...monte,
        stats: { p10: 3, p50: 3, p90: 3, mean: 3, std: 0 },
        histogram: [{ left: 3, right: 3, count: 4 }],
      }}
    />,
  );
  const chart = screen.getByRole("img");
  expect(chart.querySelectorAll('line[x1="255"]')).toHaveLength(3);
  expect(
    new Set(
      ["P10", "P50", "P90"].map((k) =>
        within(chart).getByText(k).getAttribute("y"),
      ),
    ).size,
  ).toBe(3);
});
