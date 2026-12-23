import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import {
  type PackageSpec,
  type ValidationResult,
  searchCompounds,
} from "../../api/databank";
import {
  setStudio,
  initialState,
  useStudioStore,
} from "../../state/studioStore";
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
const aromatic = {
  ...compound,
  id: "c_1_2_4_trimethylbenzene",
  name: "1,2,4-trimethylbenzene",
  helmholtz: false,
};
const refrigerant = {
  id: "1_1_1_2_tetrafluoroethane",
  name: "1,1,1,2-Tetrafluoroethane",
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
      pair: draft.components.includes(aromatic.id)
        ? ["water", aromatic.id]
        : ["ethanol", "water"],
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
const respond = async (path: string, init: RequestInit) => {
  const json = Response.json;
  if (path.endsWith("/info"))
    return json({
      methods,
      families: ["polar"],
      sources: [],
      helmholtz_fluids: [refrigerant],
      version: "1",
    });
  if (path.endsWith("/" + aromatic.id)) return json(aromatic);
  if (path.includes("compounds?")) {
    const q = new URL(path, "http://localhost").searchParams.get("q") ?? "";
    const items = [compound, aromatic].filter((c) =>
      c.name.toLowerCase().includes(q.toLowerCase()),
    );
    return json({ items, total: items.length });
  }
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
          source: "derived",
        },
      ],
    });
  if (path.endsWith("/packages"))
    return json({ rev: 0, packages: [{ name: "blend", spec }] });
  if (path.endsWith("/validate"))
    return json(response(JSON.parse(String(init.body)).spec));
  return new Response("REV_CONFLICT API", { status: 409 });
};
const fetchMock = vi.fn(respond);
beforeEach(() => {
  fetchMock.mockImplementation(respond);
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
  const derived = await screen.findByText("Derived");
  expect(derived.closest("tr")?.lastElementChild?.textContent).toBe("—");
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
  fetchMock.mockImplementation(async (path, init) =>
    path.endsWith("/validate")
      ? Response.json({ ...response(spec), ok: false })
      : respond(path, init),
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

it("labels each phase independently and omits absent equations from the package summary", async () => {
  const components = [aromatic.id, "water"];
  fetchMock.mockImplementation(async (path, init) =>
    path.includes("compounds?")
      ? Response.json({ items: [], total: 0 })
      : path.endsWith("/packages")
        ? Response.json({
            rev: 0,
            packages: [
              { name: "blend", spec: { ...spec, phases: "VL", components } },
            ],
          })
        : respond(path, init),
  );
  setStudio({
    manifest: {
      rev: 0,
      struct_hash: "",
      property_packages: [
        {
          ...existing,
          components,
          phases: [
            { name: "Vap", kind: "vapor", eos: "ideal" },
            { name: "Liq", kind: "liquid", eos: "other" },
            { name: "Sol", kind: "solid" },
          ],
        },
      ],
      reaction_packages: [],
      units: [],
    },
  });
  render(<CompoundsView />);
  await screen.findByText("Ideal, NRTL activity model");
  screen.getByRole("row", { name: "Vapor Blend Ideal" });
  screen.getByRole("row", { name: "Liquid Blend NRTL activity model" });
  await screen.findByText(aromatic.name);
  fireEvent.click(button("Edit"));
  await screen.findByRole("button", { name: "Remove " + aromatic.name });
});
it("retains chemical punctuation in chips and coefficient labels after changing search", async () => {
  render(<PackageEditor onClose={vi.fn()} />);
  for (const c of [compound, aromatic]) {
    const row = await screen.findByRole("row", { name: new RegExp(c.name) });
    fireEvent.click(within(row).getByText("Add"));
  }
  fireEvent.change(screen.getByRole("searchbox"), {
    target: { value: "water" },
  });
  expect(button("Remove " + aromatic.name).textContent).toBe(
    aromatic.name + " ×",
  );
  const pair = "Water / " + aromatic.name;
  await screen.findByText(pair);
  screen.getByLabelText(pair + " αᵢⱼ");
  screen.getByLabelText(pair + " aᵢⱼ");
  expect(screen.queryByText(/C 1 2 4 Trimethylbenzene/)).toBeNull();
});
it.each([false, true])(
  "selects a reference-only fluid with Helmholtz selected first: %s",
  async (first) => {
    fetchMock.mockImplementation(async (path, init) =>
      path.endsWith("/info")
        ? Response.json({
            methods: methods.map((m) => ({ ...m, available: true })),
            families: [],
            sources: [],
            helmholtz_fluids: [refrigerant],
          })
        : respond(path, init),
    );
    render(<PackageEditor onClose={vi.fn()} />);
    const radio = await screen.findByRole("radio", { name: /Reference fluid/ });
    if (first) fireEvent.click(radio);
    fireEvent.change(screen.getByRole("searchbox"), {
      target: { value: first ? "1_1_1_2" : "TETRAFLUORO" },
    });
    const row = await screen.findByRole("row", {
      name: /1,1,1,2-Tetrafluoroethane/,
    });
    within(row).getByText("Reference fluid");
    fireEvent.click(within(row).getByText("Add"));
    if (!first) fireEvent.click(radio);
    await waitFor(() =>
      expect(drafts().at(-1)).toMatchObject({
        method: "helmholtz",
        components: [refrigerant.id],
      }),
    );
    fireEvent.click(button("Remove " + refrigerant.name));
    screen.getByText("Compounds · 0 selected");
    expect(
      fetchMock.mock.calls.some(([path]) =>
        path.endsWith("/" + refrigerant.id),
      ),
    ).toBe(false);
  },
);

const failure = (message: string) =>
  Response.json(
    { error: { code: "VALIDATION_ERROR", message, details: {} } },
    { status: 422 },
  );
function patches() {
  return fetchMock.mock.calls
    .filter(([url]) => url === "/api/patch")
    .map(([, init]) => JSON.parse(String(init.body)));
}
it("lists removed specifications before Apply and what to specify after it", async () => {
  const removed = "FEED_1.mole_frac_comp[0,ethanol]";
  const missing = `FEED_1.mole_frac_comp[0,${aromatic.id}]`;
  fetchMock.mockImplementation(async (path, init) =>
    path === "/api/patch"
      ? Response.json({
          ok: true,
          dry_run: JSON.parse(String(init.body)).dry_run ?? false,
          rev: 0,
          state_seq: 0,
          struct_hash: "",
          dof_after: 1,
          diff_summary: { removed_specs: [removed], unspecified: [missing] },
        })
      : path === "/api/model"
        ? Response.json({ rev: 0, state_seq: 0 })
        : respond(path, init),
  );
  const onClose = vi.fn();
  const { container } = render(
    <PackageEditor existing={existing} onClose={onClose} />,
  );
  await screen.findByText("Check temperature limits.");
  // Without another compound there is nothing to check.
  expect(button("Apply").disabled).toBe(false);
  expect(patches()).toEqual([]);

  fireEvent.click(button("Remove Ethanol"));
  const row = await screen.findByRole("row", {
    name: new RegExp(aromatic.name),
  });
  fireEvent.click(within(row).getByText("Add"));
  expect(button("Apply").disabled).toBe(true);
  await screen.findByText("Apply removes these specifications");
  screen.getByText("Feed 1 · Ethanol Mole Fraction");
  screen.getByText("Specify these after Apply");
  const label = `Feed 1 · ${aromatic.name} Mole Fraction`;
  screen.getByText(label);
  expect(container.textContent).not.toMatch(BANNED);
  expect(patches().every((p) => p.dry_run)).toBe(true);

  fireEvent.click(button("Apply"));
  await waitFor(() => expect(onClose).toHaveBeenCalled());
  const { dry_run, ops } = patches().at(-1);
  expect(dry_run).toBeFalsy();
  expect(ops[0].config.$databank.components).toEqual(["water", aromatic.id]);
  expect(useStudioStore.getState().notice?.text).toBe(
    `Compounds changed. Before you run, specify: ${label}. ` +
      "Other values did not change. Check that the mole fractions of each feed add up to 1.",
  );
});
it("names the entries that prevent a compound change", async () => {
  fetchMock.mockImplementation(async (path, init) =>
    path === "/api/patch"
      ? failure(
          "Cannot remove Ethanol while other entries use it. Change or remove these first: optimization setting fs.FEED_1.mole_frac_comp[0,ethanol], settings of fs.FLASH.",
        )
      : respond(path, init),
  );
  render(<PackageEditor existing={existing} onClose={vi.fn()} />);
  await screen.findByText("Check temperature limits.");
  fireEvent.click(button("Remove Ethanol"));
  expect((await screen.findByRole("alert")).textContent).toBe(
    "Cannot remove Ethanol while other entries use it. Change or remove these first: optimization setting Feed 1 · Ethanol Mole Fraction, settings of Flash.",
  );
  expect(button("Apply").disabled).toBe(true);
});
it.each([
  "Cannot perform ideal separation. Must have one outlet for each possible combination of the chosen split_basis.",
  "ideal_split_map does not match with split_basis chosen. ideal_split_map must have a key for each component.",
])("shows an equipment error with the display name: %s", async (reason) => {
  fetchMock.mockImplementation(async (path, init) =>
    path === "/api/patch"
      ? failure(`fs.FLASH.split ${reason}`)
      : respond(path, init),
  );
  render(<PackageEditor existing={existing} onClose={vi.fn()} />);
  await screen.findByText("Check temperature limits.");
  fireEvent.click(button("Apply"));
  expect((await screen.findByRole("alert")).textContent).toBe(
    "Flash: The outlets do not match the phases or compounds of this package. Change the selection, or remove this equipment first.",
  );

  // The next draft is refused for another reason.
  fetchMock.mockImplementation(async (path, init) => {
    if (path === "/api/patch") throw new TypeError("Failed to fetch");
    return respond(path, init);
  });
  fireEvent.click(button("Remove Ethanol"));
  await screen.findByText(/^Could not check the equipment/);
  expect(screen.getByRole("alert").textContent).not.toContain("Flash");
});
it("names three entries that prevent a compound change", async () => {
  const entries = ["FEED_1", "FEED_2", "FLASH"].map(
    (unit) =>
      `optimization setting fs.${unit}.control_volume.properties_out[0.0].mole_frac_comp[ethanol]`,
  );
  fetchMock.mockImplementation(async (path, init) =>
    path === "/api/patch"
      ? failure(
          `Cannot remove Ethanol while other entries use it. Change or remove these first: ${entries.join(", ")} and 2 more.`,
        )
      : respond(path, init),
  );
  render(<PackageEditor existing={existing} onClose={vi.fn()} />);
  await screen.findByText("Check temperature limits.");
  fireEvent.click(button("Remove Ethanol"));
  const alert = (await screen.findByRole("alert")).textContent!;
  expect(alert.length).toBeGreaterThan(240);
  expect(alert).toMatch(/Feed 1.*Feed 2.*Flash.* and 2 more\.$/);
  expect(alert).not.toMatch(BANNED);
});
