import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import {
  type PackageSpec,
  type ValidationResult,
  searchCompounds,
} from "../../api/databank";
import { setStudio, initialState } from "../../state/studioStore";
import { packageOps } from "../../panels/databank/packageOps";
import { PackageEditor } from "../../panels/databank/PackageEditor";
import CompoundsView from "../../panels/workspace/CompoundsView";
const BANNED =
  /\bMCP\b|\bJSON\b|\bAPI\b|\bschema\b|\bendpoint\b|\bpatch\b|\bop\b|fs\.|m\.dual|properties\[0|T_FEED|TOL_BOT|\ba0\d\b|idaes\.models|StoichiometricReactor|GenericParameterBlock|_unit\b/;
const spec: PackageSpec = { method: "nrtl", components: ["ethanol", "water"] };
const existing = { name: "blend", type_id: "GenericParameterBlock", spec };
const compound = {
  id: "water",
  name: "Water",
  family: "polar",
  formula: "H₂O",
  cas: "7732-18-5",
  liquid_data: true,
  activity_data: true,
  helmholtz: true,
};
const methods = [
  "ideal",
  "nrtl",
  "coolprop",
  "iapws95",
  "reaktoro",
  "epc_saft",
  "helmholtz",
].map((id) => ({
  id,
  label: id,
  available: !["iapws95", "helmholtz"].includes(id),
  selectable: !["coolprop", "reaktoro", "epc_saft"].includes(id),
  phases: ["VL"],
  states: ["FTPx"],
  reason: null,
  description: "",
  bip_fields: [],
}));
const response = (draft: PackageSpec): ValidationResult => ({
  ok: true,
  spec: draft,
  type_id: existing.type_id,
  config: { $databank: draft },
  issues: [
    {
      severity: "warning",
      code: "API",
      message: "Check temperature limits.",
      components: [],
    },
  ],
  methods: [{ id: "nrtl", applicable: true, reason: null }],
  gas_only: [],
  bounds: {
    temperature: [250, 300, 400],
    pressure: [10000, 100000, 500000],
    flow: [0, 10, 100],
  },
  bips: [
    {
      pair: ["ethanol", "water"],
      source: "Handbook",
      cells: {
        alpha: {
          value: draft.bips?.[0]?.alpha ?? 0.3,
          origin:
            draft.bips?.[0]?.alpha === undefined ? "databank" : "override",
        },
        a_ij: { value: 0, origin: "default" },
      },
    },
  ],
});
const fetchMock = vi.fn(async (path: string, init: RequestInit) => {
  const json = Response.json;
  if (path.endsWith("/info"))
    return json({
      methods,
      families: ["polar"],
      sources: [],
      helmholtz_fluids: [],
      version: "1",
    });
  if (path.includes("compounds?")) return json({ items: [compound], total: 1 });
  if (path.endsWith("/water"))
    return json({
      ...compound,
      aliases: [],
      properties: [
        {
          label: "Heat capacity",
          units: "J/mol K",
          value: 42,
          t_range: [250, 400],
          derived: true,
          source: "Handbook",
        },
      ],
    });
  if (path.endsWith("/packages"))
    return json({ rev: 0, packages: [{ name: "blend", spec }] });
  if (path.endsWith("/validate"))
    return json(response(JSON.parse(String(init.body)).spec));
  return new Response("REV_CONFLICT API", { status: 409 });
});
beforeEach(() => {
  setStudio(initialState, true);
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  fetchMock.mockClear();
});
const button = (name: string) =>
  screen.getByRole("button", { name }) as HTMLButtonElement;
function drafts(): PackageSpec[] {
  return fetchMock.mock.calls
    .filter(([url]) => url.endsWith("/validate"))
    .map(([, init]) => JSON.parse(String(init.body)).spec);
}
it("encodes filters, pagination and session credentials", async () => {
  sessionStorage.setItem("studio.token", "test");
  await searchCompounds({ q: "a & b", family: "polar", limit: 12, offset: 24 });
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/databank/compounds?q=a+%26+b&family=polar&limit=12&offset=24",
    expect.objectContaining({ headers: { Authorization: "Bearer test" } }),
  );
  sessionStorage.clear();
});
it("routes creation, update and replacement through atomic edits", () => {
  const result = response(spec);
  const add = {
    op: "add_property_package",
    name: "blend",
    type_id: existing.type_id,
    config: result.config,
  };
  expect(packageOps(undefined, "blend", result)).toEqual([add]);
  expect(packageOps(existing, "blend", result)).toEqual([
    { op: "update_property_package", name: "blend", config: result.config },
  ]);
  expect(
    packageOps({ ...existing, type_id: "steam" }, "blend", result),
  ).toEqual([{ op: "remove_property_package", name: "blend" }, add]);
});
it("filters compounds and disables unsupported methods", async () => {
  render(<PackageEditor onClose={vi.fn()} />);
  fireEvent.change(await screen.findByRole("searchbox"), {
    target: { value: "water" },
  });
  fireEvent.change(screen.getByLabelText("Family"), {
    target: { value: "polar" },
  });
  expect(fetchMock.mock.calls.at(-1)?.[0]).toContain("q=water&family=polar");
  expect(
    screen.getAllByRole("radio").map((r) => (r as HTMLInputElement).disabled),
  ).toEqual([false, false, true, true, true, true, true]);
});
it("shows only engineering text including details, issues and interactions", async () => {
  setStudio({
    manifest: {
      rev: 0,
      struct_hash: "",
      property_packages: [
        {
          ...existing,
          components: spec.components,
          phases: [{ name: "Liq", kind: "liquid", eos: "other" }],
        },
      ],
      reaction_packages: [],
      units: [],
    },
  });
  const { container } = render(<CompoundsView />);
  fireEvent.click(await screen.findByText("Edit"));
  fireEvent.click(await screen.findByRole("button", { name: /▸ Water/ }));
  await screen.findByText("Derived");
  await screen.findByText("Check temperature limits.");
  screen.getByText("Not in databank — treated as ideal");
  expect(container.textContent).not.toMatch(BANNED);
  expect(container.textContent).not.toMatch(
    /\$databank|type_id|config|\ba[0-4]\b/,
  );
});
it("writes only changed fields, resets the last override and converts pressure", async () => {
  render(<PackageEditor existing={existing} onClose={vi.fn()} />);
  const alpha = await screen.findByLabelText(/αᵢⱼ/);
  fireEvent.change(alpha, { target: { value: "0.42" } });
  expect(button("Apply").disabled).toBe(true);
  await waitFor(() =>
    expect(drafts().at(-1)?.bips).toEqual([
      { pair: ["ethanol", "water"], alpha: 0.42 },
    ]),
  );
  fireEvent.click(button("Reset"));
  const pressure = screen.getByLabelText(
    "Pressure (kPa) Nominal",
  ) as HTMLInputElement;
  expect(pressure.value).toBe("100");
  fireEvent.change(pressure, { target: { value: "123.5" } });
  await waitFor(() =>
    expect(drafts().at(-1)?.bounds?.pressure).toEqual([10000, 123500, 500000]),
  );
  expect(drafts().at(-1)?.bips).toEqual([]);
  await waitFor(() => expect((alpha as HTMLInputElement).value).toBe("0.3"));
});
it("blocks invalid packages", async () => {
  fetchMock
    .mockImplementationOnce(async () =>
      Response.json({ methods, families: [], sources: [] }),
    )
    .mockImplementationOnce(async () => Response.json({ total: 0, items: [] }))
    .mockImplementationOnce(async () =>
      Response.json({ ...response(spec), ok: false }),
    );
  render(<PackageEditor existing={existing} onClose={vi.fn()} />);
  await screen.findByText("Check temperature limits.");
  expect(button("Apply").disabled).toBe(true);
});
it("reports revision conflicts without exposing server text", async () => {
  const { container } = render(
    <PackageEditor existing={existing} onClose={vi.fn()} />,
  );
  await screen.findByText("Check temperature limits.");
  fireEvent.click(button("Apply"));
  expect((await screen.findByRole("alert")).textContent).toBe(
    "The flowsheet changed while you were editing. Reload the package and apply again.",
  );
  expect(container.textContent).not.toMatch(BANNED);
});
