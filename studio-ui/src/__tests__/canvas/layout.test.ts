import { expect, it } from "vitest";
import { computeLayout, type Layout } from "../../canvas/computeLayout";
import { height, width, type Graph, type Unit } from "../../canvas/graph";

function unit(
  name: string,
  type_id = "Custom",
  inputs = ["inlet"],
  outputs = ["outlet"],
): Unit {
  return {
    name,
    type_id,
    ports: [
      ...inputs.map((name) => ({ name, role: "inlet", side: "left" }) as const),
      ...outputs.map(
        (name) =>
          ({
            name,
            role: "outlet",
            side:
              name === "vap_outlet"
                ? "top"
                : name === "liq_outlet"
                  ? "bottom"
                  : "right",
          }) as const,
      ),
    ],
  };
}

function arc(name: string, source: string, destination: string) {
  return { name, source, destination };
}

function expectForward({ positions }: Layout, ...names: string[]) {
  for (const [i, name] of names.slice(1).entries())
    expect(positions[name].x).toBeGreaterThan(positions[names[i]].x);
}

function expectOrthogonal({ routes }: Layout, graph: Graph) {
  for (const { name } of graph.arcs) {
    const points = routes[name];
    expect(points.length).toBeGreaterThanOrEqual(2);
    for (const [i, point] of points.slice(1).entries())
      expect(
        Math.min(
          Math.abs(point.x - points[i].x),
          Math.abs(point.y - points[i].y),
        ),
      ).toBeLessThan(1e-9);
  }
}

// Mirror examples/hda_membrane/flowsheet.yaml, including the unconnected
// hydrogen inlet and the package boundary between F101 and F102.
const flash = (name: string) =>
  unit(name, "Flash", ["inlet"], ["vap_outlet", "liq_outlet"]);
const product = (name: string) => unit(name, "Product", ["inlet"], []);
const hda: Graph = {
  units: [
    unit("T_FEED", "idaes.models.unit_models.feed:Feed", []),
    unit("M101", "Mixer", ["toluene_feed", "H_FEED", "recycle", "recovered"]),
    unit("H101", "Heater"),
    unit("R101", "StoichiometricReactor"),
    flash("F101"),
    unit("S101", "Separator", ["inlet"], ["purge", "recycle"]),
    unit("C101", "Compressor"),
    unit(
      "MEM101",
      "custom.membrane:H2Membrane",
      ["inlet"],
      ["permeate", "retentate"],
    ),
    unit("C102", "Compressor"),
    product("FUEL"),
    flash("F102"),
    product("BENZ"),
    product("TOL_BOT"),
  ],
  arcs: [
    arc("a01", "T_FEED.outlet", "M101.toluene_feed"),
    arc("a02", "M101.outlet", "H101.inlet"),
    arc("a03", "H101.outlet", "R101.inlet"),
    arc("a04", "R101.outlet", "F101.inlet"),
    arc("a05", "F101.vap_outlet", "S101.inlet"),
    arc("a06", "S101.recycle", "C101.inlet"),
    arc("a07", "C101.outlet", "M101.recycle"),
    arc("a08", "S101.purge", "MEM101.inlet"),
    arc("a09", "MEM101.permeate", "C102.inlet"),
    arc("a10", "C102.outlet", "M101.recovered"),
    arc("a11", "MEM101.retentate", "FUEL.inlet"),
    arc("a12", "F102.vap_outlet", "BENZ.inlet"),
    arc("a13", "F102.liq_outlet", "TOL_BOT.inlet"),
  ],
};

it.each(["declared", "reversed"])(
  "routes both HDA recycles with %s unit order",
  async (order) => {
    const units = order === "declared" ? hda.units : [...hda.units].reverse();
    const layout = await computeLayout({ ...hda, units });
    expectForward(
      layout,
      "T_FEED",
      "M101",
      "H101",
      "R101",
      "F101",
      "S101",
      "C101",
    );
    expectForward(layout, "S101", "MEM101", "C102");
    expectForward(layout, "MEM101", "FUEL");
    expectForward(layout, "F102", "BENZ");
    expectForward(layout, "F102", "TOL_BOT");
    expectOrthogonal(layout, hda);
    const { positions, routes } = layout;
    expect(positions.T_FEED.y).toBeLessThanOrEqual(positions.F102.y);
    for (const [a, b] of [
      ["C101", "MEM101"],
      ["C102", "FUEL"],
    ]) {
      expect(positions[a].x).toBe(positions[b].x);
      expect(
        Math.abs(positions[a].y - positions[b].y) - height,
      ).toBeGreaterThanOrEqual(180);
    }
    for (const [name, compressor, inlet] of [
      ["a07", "C101", 3],
      ["a10", "C102", 4],
    ] as const) {
      expect(routes[name][0]).toMatchObject({
        x: positions[compressor].x + width,
        y: positions[compressor].y + height / 2,
      });
      expect(routes[name].at(-1)!.x).toBe(positions.M101.x);
      expect(routes[name].at(-1)!.y).toBeCloseTo(
        positions.M101.y + (height * inlet) / 5,
      );
    }
  },
);

const cycle: Graph = {
  units: [unit("A"), unit("B"), unit("C")],
  arcs: [
    arc("AB", "A.outlet", "B.inlet"),
    arc("BC", "B.outlet", "C.inlet"),
    arc("CA", "C.outlet", "A.inlet"),
  ],
};

it("starts a pure cycle at the first declared unit repeatably", async () => {
  const layout = await computeLayout(cycle);
  expectForward(layout, "A", "B", "C");
  expectOrthogonal(layout, cycle);
  expect(await computeLayout(cycle)).toEqual(layout);
});

it("orders a disconnected linear train independently of a recycle loop", async () => {
  const graph = {
    units: [unit("Z"), ...cycle.units, unit("Y"), unit("X", "Feed", [])],
    arcs: [
      ...cycle.arcs,
      arc("XY", "X.outlet", "Y.inlet"),
      arc("YZ", "Y.outlet", "Z.inlet"),
    ],
  };
  const layout = await computeLayout(graph);
  expectForward(layout, "A", "B", "C");
  expectForward(layout, "X", "Y", "Z");
  expectOrthogonal(layout, graph);
});
