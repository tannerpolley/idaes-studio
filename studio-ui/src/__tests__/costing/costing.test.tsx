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
import { StudyResults } from "../../panels/costing/Results";
import { data, draft, evaluation, study, monte } from "./fixtures";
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
  tab.focus();
  expect(document.activeElement).toBe(tab);
  fireEvent.click(tab);
  await screen.findByText("Saved");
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
  fireEvent.change(screen.getAllByLabelText("Source")[0], {
    target: { value: "Plant survey" },
  });
  click("Confirm source");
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
  ).toHaveLength(2);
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
  expect(screen.getByText(/P50 3/)).toBeTruthy();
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
