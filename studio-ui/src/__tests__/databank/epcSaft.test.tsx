import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import type {
  CompoundSummary,
  MethodInfo,
  PackageSpec,
  ValidationResult,
} from "../../api/databank";
import type { PropertyCheck, PropertyPackageInfo } from "../../api/contracts";
import { api } from "../../api/http";
import { initialState, setStudio } from "../../state/studioStore";
import { PackageEditor } from "../../panels/databank/PackageEditor";
import CompoundsView from "../../panels/workspace/CompoundsView";

const BANNED =
  /\bMCP\b|\bJSON\b|\bAPI\b|\bschema\b|\bendpoint\b|\bpatch\b|\bop\b|fs\.|m\.dual|properties\[0|T_FEED|TOL_BOT|\ba0\d\b|idaes\.models|StoichiometricReactor|GenericParameterBlock|_unit\b/;

const propanol: CompoundSummary = {
  id: "1_propanol",
  name: "1-Propanol",
  formula: "C₃H₈O",
  cas: "71-23-8",
  family: "alcohol",
  liquid_data: true,
  activity_data: true,
  helmholtz: false,
  epc_saft_data: true,
};
const benzene: CompoundSummary = {
  id: "benzene",
  name: "Benzene",
  formula: "C₆H₆",
  cas: "71-43-2",
  family: "aromatic",
  liquid_data: true,
  activity_data: true,
  helmholtz: false,
  epc_saft_data: true,
};
const toluene: CompoundSummary = {
  id: "toluene",
  name: "Toluene",
  formula: "C₇H₈",
  cas: "108-88-3",
  family: "aromatic",
  liquid_data: true,
  activity_data: true,
  helmholtz: false,
  epc_saft_data: true,
};
const argon: CompoundSummary = {
  id: "argon",
  name: "Argon",
  formula: "Ar",
  cas: "7440-37-1",
  family: "inorganic",
  liquid_data: false,
  activity_data: false,
  helmholtz: false,
  epc_saft_data: false,
};

const baseMethods = (epcOverride: Partial<MethodInfo> = {}): MethodInfo[] => [
  {
    id: "ideal",
    label: "Ideal",
    description: "Ideal gas and liquid mixtures.",
    available: true,
    selectable: true,
    reason: null,
    phases: ["VL", "L", "V"],
    states: ["FTPx", "FcTP", "FpcTP", "FPhx"],
    bip_fields: [],
  },
  {
    id: "peng_robinson",
    label: "Peng–Robinson",
    description: "Cubic equation of state.",
    available: true,
    selectable: true,
    reason: null,
    phases: ["VL", "L", "V"],
    states: ["FTPx", "FcTP", "FpcTP", "FPhx"],
    bip_fields: ["kij"],
  },
  {
    id: "epc_saft",
    label: "ePC-SAFT",
    description: "Associating and polar fluid properties.",
    available: true,
    selectable: true,
    reason: null,
    phases: ["VL", "L", "V"],
    states: ["FTPx", "FcTP"],
    bip_fields: ["kij"],
    ...epcOverride,
  },
];

const sources = [
  {
    id: "feos-gross-sadowski-2002-binary/1",
    title: "Gross & Sadowski (2002) binary packet",
    license: "MIT",
    url: "https://example.org/packet",
  },
];

function validationFor(spec: PackageSpec): ValidationResult {
  const bips = [];
  if (
    (spec.method === "epc_saft" || spec.method === "peng_robinson") &&
    spec.components.length >= 2
  ) {
    const sorted = [...spec.components].sort();
    for (let i = 0; i < sorted.length; i++) {
      for (let j = i + 1; j < sorted.length; j++) {
        const pair: [string, string] = [sorted[i], sorted[j]];
        const override = spec.bips?.find(
          (r) => r.pair[0] === pair[0] && r.pair[1] === pair[1],
        );
        const sourced =
          spec.method === "epc_saft" &&
          pair[0] === "1_propanol" &&
          pair[1] === "benzene";
        bips.push({
          pair,
          source: sourced ? "feos-gross-sadowski-2002-binary/1" : null,
          cells: {
            kij:
              override?.kij !== undefined
                ? { value: override.kij, origin: "override" as const }
                : sourced
                  ? { value: 0.02, origin: "databank" as const }
                  : { value: 0, origin: "default" as const },
          },
        });
      }
    }
  }
  return {
    ok: true,
    spec,
    type_id:
      "idaes.models.properties.modular_properties.base.generic_property:GenericParameterBlock",
    config: { $databank: spec },
    issues: [],
    gas_only: [],
    bounds: {
      temperature: [280, 353, 450],
      pressure: [50000, 101325, 1000000],
      flow: [0, 1, 100],
    },
    bips,
    methods: [
      { id: "ideal", applicable: true, reason: null },
      { id: "peng_robinson", applicable: true, reason: null },
      { id: "epc_saft", applicable: true, reason: null },
    ],
  };
}

function makeFetchMock({
  epcMethod = {},
  compounds = [propanol, benzene, toluene, argon],
  helmholtzFluids = [] as { id: string; name: string }[],
  packages = [] as { name: string; spec: PackageSpec }[],
  packagesRev = 0,
  validate = validationFor,
}: {
  epcMethod?: Partial<MethodInfo>;
  compounds?: CompoundSummary[];
  helmholtzFluids?: { id: string; name: string }[];
  packages?: { name: string; spec: PackageSpec }[];
  packagesRev?: number;
  validate?: (spec: PackageSpec) => ValidationResult | Promise<ValidationResult>;
} = {}) {
  return vi.fn(async (input: string | URL | Request, init?: RequestInit) => {
    const path = String(input);
    if (path.endsWith("/api/databank/info")) {
      return Response.json({
        version: "2026.12.0",
        families: ["alcohol", "aromatic", "inorganic"],
        methods: baseMethods(epcMethod),
        sources,
        helmholtz_fluids: helmholtzFluids,
      });
    }
    if (path.includes("/api/databank/compounds?")) {
      const url = new URL(path, "http://localhost");
      const q = (url.searchParams.get("q") ?? "").toLowerCase();
      const family = url.searchParams.get("family") ?? "";
      const limit = Number(url.searchParams.get("limit") ?? 50);
      const offset = Number(url.searchParams.get("offset") ?? 0);
      const filtered = compounds.filter(
        (c) =>
          (!family || c.family === family) &&
          (!q ||
            c.name.toLowerCase().includes(q) ||
            c.cas.includes(q) ||
            c.formula.toLowerCase().includes(q)),
      );
      return Response.json({
        total: filtered.length,
        items: filtered.slice(offset, offset + limit),
      });
    }
    if (path.includes("/api/databank/compounds/")) {
      const id = decodeURIComponent(path.split("/").pop()!);
      const found = compounds.find((c) => c.id === id);
      if (found) {
        return Response.json({ ...found, aliases: [], properties: [] });
      }
      return new Response("Not found", { status: 404 });
    }
    if (path.endsWith("/api/databank/packages")) {
      return Response.json({ rev: packagesRev, packages });
    }
    if (path.endsWith("/api/databank/validate")) {
      const body = JSON.parse(String(init?.body)) as { spec: PackageSpec };
      return Response.json(await validate(body.spec));
    }
    return new Response("Not found", { status: 404 });
  });
}

beforeEach(() => {
  setStudio(initialState, true);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("shows ePC-SAFT as usable, installed-not-usable, or not installed with server reason and next step", async () => {
  // 1. Usable
  vi.stubGlobal("fetch", makeFetchMock());
  const { container, unmount } = render(<PackageEditor onClose={vi.fn()} />);
  const usableRadio = (await screen.findByRole("radio", {
    name: /ePC-SAFT/,
  })) as HTMLInputElement;
  expect(usableRadio.disabled).toBe(false);
  expect(usableRadio.closest("label")?.textContent).toContain("Available");
  expect(container.textContent).not.toMatch(BANNED);
  unmount();

  // 2. Installed, not usable (missing bridge — server omits explicit install step)
  vi.stubGlobal(
    "fetch",
    makeFetchMock({
      epcMethod: {
        available: true,
        selectable: false,
        reason: "The Engine is installed, but epcsaft-pse is missing.",
      },
    }),
  );
  const view2 = render(<PackageEditor onClose={vi.fn()} />);
  const bridgeRadio = (await screen.findByRole("radio", {
    name: /ePC-SAFT/,
  })) as HTMLInputElement;
  expect(bridgeRadio.disabled).toBe(true);
  const bridgeLabel = bridgeRadio.closest("label")?.textContent ?? "";
  expect(bridgeLabel).toContain("Installed, not usable");
  expect(bridgeLabel).toContain(
    "The Engine is installed, but epcsaft-pse is missing.",
  );
  expect(bridgeLabel).toContain(
    "Install epcsaft-pse in Studio's Python environment.",
  );
  expect(view2.container.textContent).not.toMatch(BANNED);
  view2.unmount();

  // 3. Installed, not usable (no bundled packets — server includes next step)
  vi.stubGlobal(
    "fetch",
    makeFetchMock({
      epcMethod: {
        available: true,
        selectable: false,
        reason:
          "The installed Engine has no bundled parameters. Install an Engine build that includes them.",
      },
    }),
  );
  const view3 = render(<PackageEditor onClose={vi.fn()} />);
  const packetsRadio = (await screen.findByRole("radio", {
    name: /ePC-SAFT/,
  })) as HTMLInputElement;
  expect(packetsRadio.disabled).toBe(true);
  const packetsLabel = packetsRadio.closest("label")?.textContent ?? "";
  expect(packetsLabel).toContain("Installed, not usable");
  expect(packetsLabel).toContain(
    "The installed Engine has no bundled parameters. Install an Engine build that includes them.",
  );
  view3.unmount();

  // 4. Not installed
  vi.stubGlobal(
    "fetch",
    makeFetchMock({
      epcMethod: {
        available: false,
        selectable: false,
        reason:
          "Not installed. Install the ePC-SAFT Engine and epcsaft-pse in Studio's Python environment.",
      },
    }),
  );
  const view4 = render(<PackageEditor onClose={vi.fn()} />);
  const absentRadio = (await screen.findByRole("radio", {
    name: /ePC-SAFT/,
  })) as HTMLInputElement;
  expect(absentRadio.disabled).toBe(true);
  const absentLabel = absentRadio.closest("label")?.textContent ?? "";
  expect(absentLabel).toContain("Not installed");
  expect(absentLabel).toContain(
    "Install the ePC-SAFT Engine and epcsaft-pse in Studio's Python environment.",
  );
  expect(view4.container.textContent).not.toMatch(BANNED);
});

it("marks compounds with ePC-SAFT parameters before picking and narrows search results when ePC-SAFT is chosen", async () => {
  vi.stubGlobal("fetch", makeFetchMock());
  render(<PackageEditor onClose={vi.fn()} />);

  // Before selecting ePC-SAFT, Benzene already shows ePC-SAFT coverage and Argon does not show "No ePC-SAFT"
  const benzeneRow = await screen.findByRole("row", { name: /Benzene/ });
  expect(within(benzeneRow).getByText("ePC-SAFT")).toBeTruthy();
  const argonRow = screen.getByRole("row", { name: /Argon/ });
  expect(within(argonRow).queryByText("No ePC-SAFT")).toBeNull();
  expect(
    screen.queryByRole("checkbox", {
      name: "Only compounds with ePC-SAFT parameters",
    }),
  ).toBeNull();

  // Choose ePC-SAFT: Argon is now clearly marked "No ePC-SAFT", and filter checkbox appears
  fireEvent.click(screen.getByRole("radio", { name: /ePC-SAFT/ }));
  expect(
    within(screen.getByRole("row", { name: /Argon/ })).getByText("No ePC-SAFT"),
  ).toBeTruthy();

  const filter = screen.getByRole("checkbox", {
    name: "Only compounds with ePC-SAFT parameters",
  }) as HTMLInputElement;
  expect(filter.checked).toBe(false);

  // Enable narrowing: Argon disappears, ePC-SAFT compounds remain
  fireEvent.click(filter);
  await waitFor(() =>
    expect(screen.queryByRole("row", { name: /Argon/ })).toBeNull(),
  );
  expect(screen.getByRole("row", { name: /1-Propanol/ })).toBeTruthy();
  expect(screen.getByRole("row", { name: /Benzene/ })).toBeTruthy();

  // Switch back to Peng–Robinson: filter checkbox disappears and Argon returns
  fireEvent.click(screen.getByRole("radio", { name: /Peng–Robinson/ }));
  expect(
    screen.queryByRole("checkbox", {
      name: "Only compounds with ePC-SAFT parameters",
    }),
  ).toBeNull();
  expect(await screen.findByRole("row", { name: /Argon/ })).toBeTruthy();
});

it("shows sourced and missing k_ij for ePC-SAFT without saying treated as ideal, while keeping Peng-Robinson wording", async () => {
  const fetchMock = makeFetchMock();
  vi.stubGlobal("fetch", fetchMock);
  render(<PackageEditor onClose={vi.fn()} />);

  fireEvent.click(await screen.findByRole("radio", { name: /ePC-SAFT/ }));
  for (const name of ["1-Propanol", "Benzene", "Toluene"]) {
    const row = await screen.findByRole("row", { name: new RegExp(name) });
    fireEvent.click(within(row).getByRole("button", { name: "Add" }));
  }

  // Sourced pair: 1-Propanol / Benzene has 0.02 and source title
  const sourcedRow = await screen.findByRole("row", {
    name: /1-Propanol \/ Benzene/,
  });
  const sourcedInput = within(sourcedRow).getByLabelText(
    "1-Propanol / Benzene kᵢⱼ",
  ) as HTMLInputElement;
  expect(sourcedInput.value).toBe("0.02");
  expect(
    within(sourcedRow).getByText("Gross & Sadowski (2002) binary packet"),
  ).toBeTruthy();

  // Missing pair: Benzene / Toluene says "No sourced value, using 0", never "treated as ideal"
  const missingRow = screen.getByRole("row", { name: /Benzene \/ Toluene/ });
  expect(
    within(missingRow).getByText("No sourced value, using 0"),
  ).toBeTruthy();
  expect(screen.queryByText(/treated as ideal/i)).toBeNull();

  // Edit missing k_ij and verify it sends override, then reset restores 0
  const missingInput = within(missingRow).getByLabelText(
    "Benzene / Toluene kᵢⱼ",
  ) as HTMLInputElement;
  fireEvent.change(missingInput, { target: { value: "0.015" } });
  expect(within(missingRow).getByText("Edited")).toBeTruthy();
  await waitFor(() => {
    const validateCalls = fetchMock.mock.calls.filter(([u]) =>
      String(u).endsWith("/validate"),
    );
    const last = JSON.parse(String(validateCalls.at(-1)?.[1]?.body)).spec;
    expect(last.bips).toEqual([{ pair: ["benzene", "toluene"], kij: 0.015 }]);
  });
  fireEvent.click(within(missingRow).getByRole("button", { name: "Reset" }));
  await waitFor(() => expect(missingInput.value).toBe("0"));

  // Switch to Peng–Robinson: missing k_ij keeps existing wording
  fireEvent.click(screen.getByRole("radio", { name: /Peng–Robinson/ }));
  await screen.findAllByText("Not in databank — treated as ideal");
});

it("offers only server-provided phases and state bases for ePC-SAFT", async () => {
  const fetchMock = makeFetchMock({
    epcMethod: { phases: ["VL", "L", "V"], states: ["FTPx", "FcTP"] },
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<PackageEditor onClose={vi.fn()} />);

  fireEvent.click(await screen.findByRole("radio", { name: /ePC-SAFT/ }));
  const phaseSelect = screen.getByLabelText("Phases") as HTMLSelectElement;
  const stateSelect = screen.getByLabelText("State basis") as HTMLSelectElement;

  expect(Array.from(phaseSelect.options, (o) => o.value)).toEqual([
    "VL",
    "L",
    "V",
  ]);
  expect(Array.from(stateSelect.options, (o) => o.value)).toEqual([
    "FTPx",
    "FcTP",
  ]);
  expect(Array.from(stateSelect.options, (o) => o.text)).toEqual([
    "Total flow, temperature, pressure, composition",
    "Component flows, temperature, pressure",
  ]);

  const row = await screen.findByRole("row", { name: /Benzene/ });
  fireEvent.click(within(row).getByRole("button", { name: "Add" }));
  fireEvent.change(phaseSelect, { target: { value: "L" } });
  fireEvent.change(stateSelect, { target: { value: "FcTP" } });

  await waitFor(() => {
    const validateCalls = fetchMock.mock.calls.filter(([u]) =>
      String(u).endsWith("/validate"),
    );
    const last = JSON.parse(String(validateCalls.at(-1)?.[1]?.body)).spec;
    expect(last).toMatchObject({
      method: "epc_saft",
      phases: "L",
      state: "FcTP",
      components: ["benzene"],
    });
  });
});

it("shows ePC-SAFT method name, provenance and Engine check results (loading, agrees, differs, undecided)", async () => {
  const epcSpec: PackageSpec = {
    method: "epc_saft",
    components: ["1_propanol", "benzene"],
    phases: "VL",
    state: "FTPx",
  };
  const epcPkg: PropertyPackageInfo = {
    name: "epc_vle",
    type_id:
      "idaes.models.properties.modular_properties.base.generic_property:GenericParameterBlock",
    components: ["1_propanol", "benzene"],
    phases: [
      { name: "Vap", kind: "vapor", eos: "other" },
      { name: "Liq", kind: "liquid", eos: "other" },
    ],
    state_definition: "FTPx",
    used_by: ["F101"],
    provenance: {
      engine: "epcsaft 0.2.2 (rust sha256:9f86d081)",
      sources: [
        {
          id: "feos-gross-sadowski-2001/1",
          title: "Gross & Sadowski (2001)",
          fingerprint: "sha256:aaa111",
        },
        {
          id: "feos-gross-sadowski-2002-binary/1",
          title: "Gross & Sadowski (2002) binary",
          fingerprint: "sha256:bbb222",
        },
      ],
    },
  };
  setStudio({
    rev: 4,
    stateSeq: 2,
    manifest: {
      rev: 4,
      struct_hash: "h1",
      property_packages: [epcPkg],
      reaction_packages: [],
      units: [
        {
          name: "F101",
          type_id: "idaes.models.unit_models.flash:Flash",
          property_package: "epc_vle",
        },
      ],
    },
  });
  vi.stubGlobal(
    "fetch",
    makeFetchMock({
      packagesRev: 4,
      packages: [{ name: "epc_vle", spec: epcSpec }],
    }),
  );

  let resolveDiag!: (val: {
    rev: number;
    state_seq: number;
    report: { dof: number; property_checks: PropertyCheck[] };
  }) => void;
  const diagSpy = vi.spyOn(api, "diagnostics").mockImplementation(
    () =>
      new Promise((resolve) => {
        resolveDiag = resolve as typeof resolveDiag;
      }),
  );

  const { container } = render(<CompoundsView />);

  // Method name is "ePC-SAFT" instead of "other" in Packages and Phases tables
  const pkgTable = await screen.findByRole("table", {
    name: "Property packages",
  });
  const pkgRow = within(pkgTable).getByRole("row", { name: /Epc VLE/ });
  expect(within(pkgRow).getByText("ePC-SAFT")).toBeTruthy();
  expect(screen.queryByText(/^Other$/)).toBeNull();
  expect(
    screen.getByRole("row", { name: "Vapor Epc VLE ePC-SAFT" }),
  ).toBeTruthy();
  expect(
    screen.getByRole("row", { name: "Liquid Epc VLE ePC-SAFT" }),
  ).toBeTruthy();

  // Engine identity and parameter sources shown
  expect(screen.getByText("epcsaft 0.2.2 (rust sha256:9f86d081)")).toBeTruthy();
  expect(screen.getByText("Gross & Sadowski (2001)")).toBeTruthy();
  expect(screen.getByText("feos-gross-sadowski-2001/1")).toBeTruthy();
  expect(screen.getByText("sha256:aaa111")).toBeTruthy();
  expect(screen.getByText("Gross & Sadowski (2002) binary")).toBeTruthy();

  // Click Check against Engine -> loading state
  const checkBtn = screen.getByRole("button", { name: "Check against Engine" });
  fireEvent.click(checkBtn);
  expect(diagSpy).toHaveBeenCalledWith({ checks: ["property_reference"] });
  expect(
    screen.getByText("Checking solved states against Engine…"),
  ).toBeTruthy();
  expect(
    (
      screen.getByRole("button", {
        name: "Checking against Engine…",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(true);

  const checks: PropertyCheck[] = [
    {
      state: "fs.F101.control_volume.properties_out[0.0]",
      quantity: "Vapor fraction",
      value: 0.4737700937,
      reference: 0.4737672647,
      units: "1",
      status: "agrees",
      message: "Within 1e-4 tolerance of native equilibrium solve.",
    },
    {
      state: "Flash near-azeotrope outlet",
      quantity: "Vapor fraction",
      value: 0.178,
      reference: 0,
      units: "dimensionless",
      status: "differs",
      message: "Below bubble point; smoothing produced vapor.",
    },
    {
      state: "Liquid split probe",
      quantity: "Phase split",
      value: 0.5,
      reference: null,
      units: "",
      status: "undecided",
      message: "Engine equilibrium discovery did not resolve.",
    },
  ];
  resolveDiag({
    rev: 4,
    state_seq: 2,
    report: { dof: 0, property_checks: checks },
  });

  // Check summary, rows, statuses (non-color text + symbols) and server messages
  expect(
    await screen.findByText("3 checks · 1 agree · 1 differ · 1 undecided"),
  ).toBeTruthy();
  expect(screen.getByText("✓ Agrees")).toBeTruthy();
  expect(screen.getByText("✕ Differs")).toBeTruthy();
  expect(screen.getByText("? Undecided")).toBeTruthy();
  expect(screen.getByText("0.4737701")).toBeTruthy();
  expect(screen.getByText("0.4737673")).toBeTruthy();
  expect(
    screen.getByText("Within 1e-4 tolerance of native equilibrium solve."),
  ).toBeTruthy();
  expect(
    screen.getByText("Below bubble point; smoothing produced vapor."),
  ).toBeTruthy();
  expect(
    screen.getByText("Engine equilibrium discovery did not resolve."),
  ).toBeTruthy();

  // Pyomo path was formatted cleanly; zero banned jargon anywhere
  expect(container.textContent).not.toMatch(BANNED);
});

it("handles no-solution, Engine-missing and error states for Check against Engine", async () => {
  const epcPkg: PropertyPackageInfo = {
    name: "epc_vle",
    type_id:
      "idaes.models.properties.modular_properties.base.generic_property:GenericParameterBlock",
    components: ["benzene", "toluene"],
    phases: [{ name: "Liq", kind: "liquid", eos: "other" }],
    state_definition: "FTPx",
    provenance: {
      engine: "epcsaft 0.2.2",
      sources: [],
    },
  };
  setStudio({
    rev: 1,
    stateSeq: 1,
    manifest: {
      rev: 1,
      struct_hash: "h2",
      property_packages: [epcPkg],
      reaction_packages: [],
      units: [],
    },
  });
  vi.stubGlobal(
    "fetch",
    makeFetchMock({
      packagesRev: 1,
      packages: [
        {
          name: "epc_vle",
          spec: {
            method: "epc_saft",
            components: ["benzene", "toluene"],
            phases: "L",
            state: "FTPx",
          },
        },
      ],
    }),
  );

  // 1. No-solution state (empty property_checks)
  const diagSpy = vi.spyOn(api, "diagnostics").mockResolvedValueOnce({
    rev: 1,
    state_seq: 1,
    report: { dof: 0, property_checks: [] } as never,
  });
  render(<CompoundsView />);
  const checkBtn = await screen.findByRole("button", {
    name: "Check against Engine",
  });
  fireEvent.click(checkBtn);
  expect(await screen.findByText(/No solution to check/)).toBeTruthy();
  expect(
    screen.getByText(
      /Solve the flowsheet first, then run Check against Engine/,
    ),
  ).toBeTruthy();

  // 2. Engine-missing from diagnostics warning
  diagSpy.mockResolvedValueOnce({
    rev: 1,
    state_seq: 1,
    report: {
      dof: 0,
      property_checks: [],
      warnings: [
        {
          code: "property_reference_unavailable",
          message:
            "Not installed. Install the ePC-SAFT Engine and epcsaft-pse in Studio's Python environment.",
        },
      ],
    } as never,
  });
  fireEvent.click(checkBtn);
  expect(await screen.findByText(/Engine unavailable/)).toBeTruthy();
  expect(
    screen.getByText(
      /Install the ePC-SAFT Engine and epcsaft-pse in Studio's Python environment/,
    ),
  ).toBeTruthy();

  // 3. Generic error state
  diagSpy.mockRejectedValueOnce(new Error("500 Kernel timed out"));
  fireEvent.click(checkBtn);
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("Check failed");
  expect(alert.textContent).toContain("Kernel timed out");
  cleanup();

  // 4. Engine-missing reported directly by databank info disables Check against Engine
  vi.stubGlobal(
    "fetch",
    makeFetchMock({
      epcMethod: {
        available: false,
        selectable: false,
        reason:
          "Not installed. Install the ePC-SAFT Engine and epcsaft-pse in Studio's Python environment.",
      },
      packagesRev: 1,
      packages: [
        {
          name: "epc_vle",
          spec: {
            method: "epc_saft",
            components: ["benzene", "toluene"],
            phases: "L",
            state: "FTPx",
          },
        },
      ],
    }),
  );
  render(<CompoundsView />);
  await waitFor(() =>
    expect(
      (
        screen.getByRole("button", {
          name: "Check against Engine",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(true),
  );
  expect(
    screen.getByText(
      /Install the ePC-SAFT Engine and epcsaft-pse in Studio's Python environment/,
    ),
  ).toBeTruthy();
});

it("hides Liquid data and Gas only tags for databank compounds when ePC-SAFT is selected", async () => {
  const butanol: CompoundSummary = {
    id: "1_butanol",
    name: "1-Butanol",
    formula: "C₄H₁₀O",
    cas: "71-36-3",
    family: "alcohol",
    liquid_data: false,
    activity_data: false,
    helmholtz: false,
    epc_saft_data: true,
  };
  vi.stubGlobal(
    "fetch",
    makeFetchMock({
      compounds: [butanol, benzene, argon],
      helmholtzFluids: [{ id: "water_ref", name: "Water (Reference)" }],
    }),
  );
  render(<PackageEditor onClose={vi.fn()} />);

  // With Ideal selected, Liquid data / Gas only are shown
  const butanolRow = await screen.findByRole("row", { name: /1-Butanol/ });
  expect(within(butanolRow).getByText("Gas only")).toBeTruthy();
  expect(
    within(screen.getByRole("row", { name: /Benzene/ })).getByText(
      "Liquid data",
    ),
  ).toBeTruthy();

  // Switch to ePC-SAFT: Liquid data / Gas only are hidden for databank compounds
  fireEvent.click(screen.getByRole("radio", { name: /ePC-SAFT/ }));
  expect(
    within(screen.getByRole("row", { name: /1-Butanol/ })).queryByText(
      "Gas only",
    ),
  ).toBeNull();
  expect(
    within(screen.getByRole("row", { name: /1-Butanol/ })).getByText(
      "ePC-SAFT",
    ),
  ).toBeTruthy();
  expect(
    within(screen.getByRole("row", { name: /Benzene/ })).queryByText(
      "Liquid data",
    ),
  ).toBeNull();
  expect(
    within(screen.getByRole("row", { name: /Argon/ })).queryByText("Gas only"),
  ).toBeNull();
  expect(
    within(screen.getByRole("row", { name: /Argon/ })).getByText("No ePC-SAFT"),
  ).toBeTruthy();

  // Switch back to Peng–Robinson: tags return
  fireEvent.click(screen.getByRole("radio", { name: /Peng–Robinson/ }));
  expect(
    within(await screen.findByRole("row", { name: /1-Butanol/ })).getByText(
      "Gas only",
    ),
  ).toBeTruthy();
  expect(
    within(screen.getByRole("row", { name: /Benzene/ })).getByText(
      "Liquid data",
    ),
  ).toBeTruthy();
});

it("resets offset and clears reference family when switching back to ePC-SAFT with filter enabled", async () => {
  const manyCompounds: CompoundSummary[] = Array.from(
    { length: 120 },
    (_, i) => ({
      id: `cmp_${i}`,
      name: i < 10 ? `EpcFluid-${i + 1}` : `OtherFluid-${i + 1}`,
      formula: "CH₄",
      cas: `100-00-${i}`,
      family: i < 10 ? "alcohol" : "aromatic",
      liquid_data: true,
      activity_data: true,
      helmholtz: false,
      epc_saft_data: i < 10,
    }),
  );
  vi.stubGlobal(
    "fetch",
    makeFetchMock({
      compounds: manyCompounds,
      helmholtzFluids: [{ id: "r134a", name: "R-134a" }],
    }),
  );
  render(<PackageEditor onClose={vi.fn()} />);

  // Turn ePC-SAFT filter on
  fireEvent.click(await screen.findByRole("radio", { name: /ePC-SAFT/ }));
  fireEvent.click(
    screen.getByRole("checkbox", {
      name: "Only compounds with ePC-SAFT parameters",
    }),
  );
  await screen.findByRole("row", { name: /EpcFluid-1\b/ });

  // (a) Switch to Peng–Robinson, page to 101–120, switch back to ePC-SAFT
  fireEvent.click(screen.getByRole("radio", { name: /Peng–Robinson/ }));
  await screen.findByText(/1–50 of 120/);
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
  await screen.findByText(/51–100 of 120/);
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
  await screen.findByText(/101–120 of 120/);

  fireEvent.click(screen.getByRole("radio", { name: /ePC-SAFT/ }));
  expect(
    await screen.findByRole("row", { name: /EpcFluid-1\b/ }),
  ).toBeTruthy();
  expect(
    screen.queryByText("No matching compounds with ePC-SAFT parameters."),
  ).toBeNull();

  // (b) Switch to Peng–Robinson, choose Reference fluids, switch back to ePC-SAFT
  fireEvent.click(screen.getByRole("radio", { name: /Peng–Robinson/ }));
  const familySelect = screen.getByLabelText("Family") as HTMLSelectElement;
  fireEvent.change(familySelect, { target: { value: "reference" } });
  await screen.findByRole("row", { name: /R-134a/ });

  fireEvent.click(screen.getByRole("radio", { name: /ePC-SAFT/ }));
  expect(familySelect.value).toBe("");
  expect(
    await screen.findByRole("row", { name: /EpcFluid-1\b/ }),
  ).toBeTruthy();
  expect(
    screen.queryByText("No matching compounds with ePC-SAFT parameters."),
  ).toBeNull();
});

it("places Engine check results directly below the header above package cards and announces completion", async () => {
  const epcPkg: PropertyPackageInfo = {
    name: "epc_vle",
    type_id:
      "idaes.models.properties.modular_properties.base.generic_property:GenericParameterBlock",
    components: ["1_propanol", "benzene"],
    phases: [{ name: "Liq", kind: "liquid", eos: "other" }],
    state_definition: "FTPx",
    provenance: {
      engine: "epcsaft 0.2.2",
      sources: [
        {
          id: "feos-gross-sadowski-2001/1",
          title: "Gross & Sadowski (2001)",
          fingerprint: "sha256:aaa111",
        },
      ],
    },
  };
  setStudio({
    rev: 2,
    stateSeq: 1,
    manifest: {
      rev: 2,
      struct_hash: "h3",
      property_packages: [epcPkg],
      reaction_packages: [],
      units: [],
    },
  });
  vi.stubGlobal(
    "fetch",
    makeFetchMock({
      packagesRev: 2,
      packages: [
        {
          name: "epc_vle",
          spec: {
            method: "epc_saft",
            components: ["1_propanol", "benzene"],
            phases: "VL",
            state: "FTPx",
          },
        },
      ],
    }),
  );
  vi.spyOn(api, "diagnostics").mockResolvedValueOnce({
    rev: 2,
    state_seq: 1,
    report: {
      dof: 0,
      property_checks: [
        {
          state: "Flash outlet",
          quantity: "Vapor fraction",
          value: 0.5,
          reference: 0.5,
          units: "1",
          status: "agrees",
          message: "Within tolerance.",
        },
      ],
    },
  });

  const { container } = render(<CompoundsView />);
  fireEvent.click(
    await screen.findByRole("button", { name: "Check against Engine" }),
  );
  const summary = await screen.findByText("1 check · 1 agree");
  expect(summary.getAttribute("role")).toBe("status");
  expect(summary.closest("[aria-live='polite']")).toBeTruthy();

  const header = container.querySelector(".db-engine-header")!;
  const results = container.querySelector(".db-check-results")!;
  const firstCard = container.querySelector(".db-provenance-card")!;
  expect(
    header.compareDocumentPosition(results) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(
    results.compareDocumentPosition(firstCard) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
});

it("never flashes stale Engine check rows after a new solve or revision change", async () => {
  const epcPkg: PropertyPackageInfo = {
    name: "epc_vle",
    type_id:
      "idaes.models.properties.modular_properties.base.generic_property:GenericParameterBlock",
    components: ["1_propanol", "benzene"],
    phases: [{ name: "Liq", kind: "liquid", eos: "other" }],
    state_definition: "FTPx",
    provenance: { engine: "epcsaft 0.2.2", sources: [] },
  };
  const oldCheck: PropertyCheck = {
    state: "Flash outlet",
    quantity: "Vapor fraction",
    value: 0.45,
    reference: 0.45,
    units: "1",
    status: "agrees",
    message: "Within tolerance.",
  };
  setStudio({
    rev: 4,
    stateSeq: 2,
    diagnostics: { dof: 0, property_checks: [oldCheck] },
    manifest: {
      rev: 4,
      struct_hash: "h4",
      property_packages: [epcPkg],
      reaction_packages: [],
      units: [],
    },
  });
  vi.stubGlobal(
    "fetch",
    makeFetchMock({
      packagesRev: 4,
      packages: [
        {
          name: "epc_vle",
          spec: {
            method: "epc_saft",
            components: ["1_propanol", "benzene"],
            phases: "VL",
            state: "FTPx",
          },
        },
      ],
    }),
  );
  vi.spyOn(api, "diagnostics").mockResolvedValueOnce({
    rev: 4,
    state_seq: 2,
    report: { dof: 0, property_checks: [oldCheck] },
  });

  render(<CompoundsView />);

  // Store fallback from earlier diagnostics must not show on mount
  expect(screen.queryByText("✓ Agrees")).toBeNull();

  // Run check at stateSeq 2 -> shows row
  fireEvent.click(
    await screen.findByRole("button", { name: "Check against Engine" }),
  );
  expect(await screen.findByText("✓ Agrees")).toBeTruthy();

  // New solve advances stateSeq to 3 while store.diagnostics still holds oldCheck
  act(() => {
    setStudio({
      stateSeq: 3,
      diagnostics: { dof: 0, property_checks: [oldCheck] },
    });
  });
  expect(screen.queryByText("✓ Agrees")).toBeNull();
  expect(
    screen.queryByRole("table", { name: "Engine check results" }),
  ).toBeNull();
});

it("lists every k_ij pair with value and origin on each package card, handling loading, failure and single-compound packages", async () => {
  const mixSpec: PackageSpec = {
    method: "epc_saft",
    components: ["1_propanol", "benzene", "toluene"],
    phases: "VL",
    state: "FTPx",
    bips: [{ pair: ["1_propanol", "toluene"], kij: 0.045 }],
  };
  const pureSpec: PackageSpec = {
    method: "epc_saft",
    components: ["benzene"],
    phases: "L",
    state: "FTPx",
  };
  const mixPkg: PropertyPackageInfo = {
    name: "epc_mix",
    type_id:
      "idaes.models.properties.modular_properties.base.generic_property:GenericParameterBlock",
    components: ["1_propanol", "benzene", "toluene"],
    phases: [{ name: "Liq", kind: "liquid", eos: "other" }],
    state_definition: "FTPx",
    provenance: { engine: "epcsaft 0.2.2", sources: [] },
  };
  const purePkg: PropertyPackageInfo = {
    name: "epc_pure",
    type_id:
      "idaes.models.properties.modular_properties.base.generic_property:GenericParameterBlock",
    components: ["benzene"],
    phases: [{ name: "Liq", kind: "liquid", eos: "other" }],
    state_definition: "FTPx",
    provenance: { engine: "epcsaft 0.2.2", sources: [] },
  };
  setStudio({
    rev: 1,
    stateSeq: 1,
    manifest: {
      rev: 1,
      struct_hash: "h5",
      property_packages: [mixPkg, purePkg],
      reaction_packages: [],
      units: [],
    },
  });

  let resolveMix!: (result: ValidationResult) => void;
  const validateMock = vi.fn(
    (spec: PackageSpec) =>
      new Promise<ValidationResult>((resolve) => {
        resolveMix = resolve;
        void spec;
      }),
  );
  vi.stubGlobal(
    "fetch",
    makeFetchMock({
      packagesRev: 1,
      packages: [
        { name: "epc_mix", spec: mixSpec },
        { name: "epc_pure", spec: pureSpec },
      ],
      validate: validateMock,
    }),
  );

  const { container, unmount } = render(<CompoundsView />);

  // Single-compound package shows single-compound note without calling validatePackage for it
  expect(
    await screen.findByText(
      "Single-compound package — no binary interaction pairs.",
    ),
  ).toBeTruthy();
  // Multi-compound package shows loading state while validatePackage is pending
  expect(await screen.findByText("Loading binary interactions…")).toBeTruthy();
  expect(validateMock).toHaveBeenCalledTimes(1);

  resolveMix(validationFor(mixSpec));

  const bipTable = await screen.findByRole("table", {
    name: /binary interactions/i,
  });
  const sourcedRow = within(bipTable).getByRole("row", {
    name: /1-Propanol \/ Benzene/,
  });
  expect(within(sourcedRow).getByText("0.02")).toBeTruthy();
  expect(within(sourcedRow).getByText("Sourced")).toBeTruthy();
  expect(
    within(sourcedRow).getByText("Gross & Sadowski (2002) binary packet"),
  ).toBeTruthy();

  const editedRow = within(bipTable).getByRole("row", {
    name: /1-Propanol \/ Toluene/,
  });
  expect(within(editedRow).getByText("0.045")).toBeTruthy();
  expect(within(editedRow).getByText("Entered by user")).toBeTruthy();

  const defaultRow = within(bipTable).getByRole("row", {
    name: /Benzene \/ Toluene/,
  });
  expect(within(defaultRow).getByText("0")).toBeTruthy();
  expect(
    within(defaultRow).getByText("No sourced value, using 0"),
  ).toBeTruthy();
  expect(container.textContent).not.toMatch(BANNED);
  unmount();

  // Failure state when validatePackage fails
  const baseFetch = makeFetchMock({
    packagesRev: 1,
    packages: [{ name: "epc_mix", spec: mixSpec }],
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string | URL | Request, init?: RequestInit) => {
      if (String(input).endsWith("/api/databank/validate")) {
        return new Response("boom", { status: 500 });
      }
      return baseFetch(input, init);
    }),
  );
  setStudio({
    rev: 1,
    stateSeq: 1,
    manifest: {
      rev: 1,
      struct_hash: "h5",
      property_packages: [mixPkg],
      reaction_packages: [],
      units: [],
    },
  });
  render(<CompoundsView />);
  expect(
    await screen.findByText("Could not load binary interactions."),
  ).toBeTruthy();
});

it("shows Entered by user as the source for an edited k_ij and restores paper source on reset", async () => {
  vi.stubGlobal("fetch", makeFetchMock());
  render(<PackageEditor onClose={vi.fn()} />);

  fireEvent.click(await screen.findByRole("radio", { name: /ePC-SAFT/ }));
  for (const name of ["1-Propanol", "Benzene"]) {
    const row = await screen.findByRole("row", { name: new RegExp(name) });
    fireEvent.click(within(row).getByRole("button", { name: "Add" }));
  }

  const row = await screen.findByRole("row", { name: /1-Propanol \/ Benzene/ });
  expect(
    within(row).getByText("Gross & Sadowski (2002) binary packet"),
  ).toBeTruthy();

  const input = within(row).getByLabelText("1-Propanol / Benzene kᵢⱼ");
  fireEvent.change(input, { target: { value: "0.035" } });
  expect(within(row).getByText("Entered by user")).toBeTruthy();
  expect(
    within(row).queryByText("Gross & Sadowski (2002) binary packet"),
  ).toBeNull();

  fireEvent.click(within(row).getByRole("button", { name: "Reset" }));
  expect(
    within(row).getByText("Gross & Sadowski (2002) binary packet"),
  ).toBeTruthy();
  expect(within(row).queryByText("Entered by user")).toBeNull();
});

it("shows readable server error on Apply while keeping fallback for unreadable errors and revision conflicts", async () => {
  const existing = {
    name: "epc_vle",
    type_id:
      "idaes.models.properties.modular_properties.base.generic_property:GenericParameterBlock",
    spec: {
      method: "epc_saft" as const,
      components: ["1_propanol", "benzene"],
      phases: "VL" as const,
      state: "FTPx" as const,
    },
  };
  vi.stubGlobal("fetch", makeFetchMock());

  // 1. Readable plain-text server rejection
  const patchSpy = vi.spyOn(api, "patch").mockResolvedValueOnce({
    ok: false,
    dry_run: false,
    rev: 0,
    state_seq: 0,
    struct_hash: "",
    errors: [
      {
        code: "VALIDATION_ERROR",
        message: "Tray columns do not support ePC-SAFT packages yet.",
      },
    ],
  });

  const { container } = render(
    <PackageEditor existing={existing} onClose={vi.fn()} />,
  );
  const applyBtn = screen.getByRole("button", {
    name: "Apply",
  }) as HTMLButtonElement;
  await waitFor(() => expect(applyBtn.disabled).toBe(false));
  fireEvent.click(applyBtn);
  expect((await screen.findByRole("alert")).textContent).toBe(
    "Tray columns do not support ePC-SAFT packages yet.",
  );
  expect(container.textContent).not.toMatch(BANNED);

  // 2. Unreadable technical / banned server message falls back to generic guidance
  patchSpy.mockRejectedValueOnce(
    new Error('400 {"detail":"Invalid JSON schema in patch op"}'),
  );
  fireEvent.click(applyBtn);
  await waitFor(() =>
    expect(screen.getByRole("alert").textContent).toBe(
      "Could not apply this package. Check the compounds, phases and the equipment that uses this package.",
    ),
  );
  expect(container.textContent).not.toMatch(BANNED);

  // 3. Revision conflict keeps dedicated conflict message
  patchSpy.mockRejectedValueOnce(new Error("409 REV_CONFLICT"));
  fireEvent.click(applyBtn);
  await waitFor(() =>
    expect(screen.getByRole("alert").textContent).toBe(
      "The flowsheet changed while you were editing. Reload the package and apply again.",
    ),
  );
});

it("states what Check against Engine compares beside the button", async () => {
  const epcPkg: PropertyPackageInfo = {
    name: "epc_vle",
    type_id:
      "idaes.models.properties.modular_properties.base.generic_property:GenericParameterBlock",
    components: ["1_propanol", "benzene"],
    phases: [{ name: "Liq", kind: "liquid", eos: "other" }],
    state_definition: "FTPx",
    provenance: { engine: "epcsaft 0.2.2", sources: [] },
  };
  setStudio({
    rev: 1,
    stateSeq: 1,
    manifest: {
      rev: 1,
      struct_hash: "h8",
      property_packages: [epcPkg],
      reaction_packages: [],
      units: [],
    },
  });
  vi.stubGlobal(
    "fetch",
    makeFetchMock({
      packagesRev: 1,
      packages: [
        {
          name: "epc_vle",
          spec: {
            method: "epc_saft",
            components: ["1_propanol", "benzene"],
            phases: "VL",
            state: "FTPx",
          },
        },
      ],
    }),
  );

  const { container } = render(<CompoundsView />);
  const checkBtn = await screen.findByRole("button", {
    name: "Check against Engine",
  });
  const checkBar = checkBtn.closest(".db-engine-check-bar")!;
  expect(checkBar.textContent).toContain(
    "Compares vapor fraction, number of liquid phases and phase compositions, not duty, enthalpy or density.",
  );
  expect(container.textContent).not.toMatch(BANNED);
});
