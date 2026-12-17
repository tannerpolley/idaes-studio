import { afterEach, beforeEach, expect, it } from "vitest";
import { cleanup, render, screen, fireEvent } from "@testing-library/react";
import {
  initialState,
  setStudio,
  useStudioStore,
} from "../../state/studioStore";
import { StatusBar } from "../../shell/StatusBar";
import panels from "../../panels/workspace";
import { streamCSV } from "../../panels/workspace/StreamTable";

const Compounds = panels["Compounds & Thermodynamics"],
  Streams = panels["Stream Table"],
  Report = panels["Summary Report"];
beforeEach(() => {
  setStudio({
    unitSystem: "Metric",
    projection: {
      rev: 1,
      state_seq: 1,
      struct_hash: "abc",
      dof: 0,
      streams: [
        {
          name: "fs.a01",
          source: "fs.T_FEED.outlet",
          destination: "fs.M101.inlet",
          values: {
            temperature: 273.15,
            pressure: 101325,
            "mole_frac_comp[toluene]": 0.8,
          },
        },
      ],
      variables: [
        { name: "fs.H101.heat_duty[0]", fixed: true, value: 2000, units: "W" },
      ],
    },
    manifest: {
      rev: 1,
      struct_hash: "abc",
      units: [
        {
          name: "H101",
          type_id: "Heater",
          energy: [
            {
              unit: "H101",
              id: "heat",
              target: "H101.heat_duty[0]",
              variable: "fs.H101.heat_duty[0]",
              kind: "heat",
            },
          ],
        },
      ],
      property_packages: [
        {
          name: "bt_vle",
          type_id: "GenericParameterBlock",
          used_by: ["T_FEED"],
          components: ["toluene"],
          phases: [{ kind: "vapor", name: "Vap", eos: "peng_robinson" }],
        },
      ],
      reaction_packages: [
        {
          name: "hda_rxn",
          type_id: "rxn",
          reactions: [
            {
              kind: "rate",
              name: "R1",
              stoichiometry: {
                "Vap:toluene": -1,
                "Vap:hydrogen": -1,
                "Vap:benzene": 1,
                "Vap:methane": 1,
              },
            },
          ],
        },
      ],
    },
  });
});
afterEach(() => {
  cleanup();
  setStudio(initialState, true);
  localStorage.removeItem("studio.unitSystem");
});
it("formats thermodynamics and reaction chemistry", () => {
  const { container } = render(<Compounds />);
  for (const text of [
    "Toluene",
    "Peng–Robinson",
    "Benzene–Toluene VLE",
    "HDA Reactions",
    "Toluene + Hydrogen → Benzene + Methane",
  ])
    expect(container.textContent).toContain(text);
  expect(container.textContent).not.toMatch(
    /GenericParameterBlock|T_FEED|Vap:/,
  );
});
it("selects streams and exports the displayed field quantities", () => {
  render(
    <>
      <StatusBar />
      <Streams />
    </>,
  );
  fireEvent.click(screen.getByText("Stream 1"));
  expect(useStudioStore.getState().selectedArcId).toBe("a01");
  expect(screen.getByText("2 kW")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Unit System"), {
    target: { value: "Field" },
  });
  expect(localStorage.getItem("studio.unitSystem")).toBe("Field");
  for (const text of [
    "°F",
    "32",
    "psia",
    "14.696",
    "Toluene Mole Fraction",
    "Energy Streams",
  ])
    expect(screen.getByText(text)).toBeTruthy();
  const csv = streamCSV(useStudioStore.getState());
  expect(csv).toContain("Temperature (°F),Pressure (psia)");
  expect(csv).toContain("Stream 1,32,14.696");
  expect(csv).not.toMatch(/fs\.|a01|T_FEED/);
});
it("reports equipment duty and fixed specifications without internal names", () => {
  const { container } = render(<Report />);
  expect(screen.getAllByText("2 kW")).toHaveLength(2);
  expect(container.textContent).toContain("Reactor Preheater");
  expect(container.textContent).not.toMatch(/fs\.|H101|heat_duty/);
});
