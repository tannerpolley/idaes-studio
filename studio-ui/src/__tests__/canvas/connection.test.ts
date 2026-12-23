import { expect, it } from "vitest";
import { connectionProblem } from "../../canvas/connection";
import { graphOf } from "../../canvas/graph";

const model = {
  rev: 1,
  state_seq: 1,
  dof: 0,
  struct_hash: "x",
  topology: {
    units: {
      Feed1: { type_id: "x:Feed", ports: ["outlet"] },
      Feed2: { type_id: "x:Feed", ports: ["outlet"] },
      Mixer1: { type_id: "x:Mixer", ports: ["inlet_1", "recycle", "outlet"] },
      Heater1: { type_id: "x:Heater", ports: ["inlet", "outlet"] },
    },
    arcs: {
      S1: { source: "fs.Feed1.outlet", destination: "fs.Mixer1.inlet_1" },
    },
  },
};
const equipment = [
  {
    name: "Mixer1",
    type_id: "x:Mixer",
    ports: [
      { name: "inlet_1", direction: "inlet" as const },
      { name: "recycle", direction: "inlet" as const },
      { name: "outlet", direction: "outlet" as const },
    ],
  },
];
const graph = graphOf(model, "SI", equipment);
function problem(from: string, to: string, ignoreArc?: string) {
  const [source, sourceHandle] = from.split(".");
  const [target, targetHandle] = to.split(".");
  return connectionProblem(
    graph,
    { source, sourceHandle, target, targetHandle },
    ignoreArc,
  );
}

it("allows an outlet to a free inlet, including one whose name hides its direction", () => {
  expect(problem("Mixer1.outlet", "Heater1.inlet")).toBeNull();
  expect(problem("Heater1.outlet", "Mixer1.recycle")).toBeNull();
});
it("rejects a stream from equipment to itself", () => {
  expect(problem("Heater1.outlet", "Heater1.inlet")).toBe(
    "A stream cannot connect Heater 1 to itself",
  );
});
it("rejects ports facing the wrong way", () => {
  expect(problem("Heater1.inlet", "Mixer1.recycle")).toMatch(
    /both ports are inlets/i,
  );
  expect(problem("Feed2.outlet", "Heater1.outlet")).toMatch(
    /both ports are outlets/i,
  );
  expect(problem("Heater1.inlet", "Mixer1.outlet")).toMatch(
    /from an outlet to an inlet/,
  );
});
it("rejects a used port at either end and names its stream", () => {
  expect(problem("Feed2.outlet", "Mixer1.inlet_1")).toBe(
    "Mixer 1 Inlet 1 is already connected to Stream 1",
  );
  expect(problem("Feed1.outlet", "Heater1.inlet")).toMatch(
    /connected to Stream 1/,
  );
});
it("lets a stream being moved keep its own ports but not take another's", () => {
  expect(problem("Feed1.outlet", "Mixer1.inlet_1", "S1")).toBeNull();
  expect(problem("Feed1.outlet", "Heater1.inlet", "S1")).toBeNull();
  expect(problem("Feed2.outlet", "Mixer1.inlet_1", "S2")).not.toBeNull();
});
