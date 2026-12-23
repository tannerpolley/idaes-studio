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
import type { ModelProjection } from "../../api/contracts";
import SpecFlipPanel from "../../panels/SpecFlipPanel";
import {
  initialState,
  setStudio,
  useStudioStore,
} from "../../state/studioStore";

const flow = "fs.Feed.flow_mol";
const model: ModelProjection = {
  rev: 4,
  state_seq: 2,
  dof: 0,
  struct_hash: "abc",
  variables: [
    { name: flow, value: 10, lb: 0, ub: 100, units: "mol/s", fixed: true },
  ],
};

beforeEach(() => {
  setStudio({
    ...initialState,
    projection: model,
    rev: 4,
    stateSeq: 2,
    displayUnits: { [flow]: "kmol/h" },
  });
  vi.spyOn(api, "patch").mockResolvedValue({
    ...model,
    dry_run: true,
    ok: true,
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const input = (name: string) => screen.getByLabelText(name) as HTMLInputElement;
const draft = () => useStudioStore.getState().specDrafts[flow];

/** Replace the field's content one key at a time, as a browser would. */
function type(el: HTMLInputElement, text: string) {
  act(() => el.focus());
  let next = "";
  return [...text].map((key) => {
    next += key;
    if (key === ".") return next; // browsers report no change until a digit follows
    fireEvent.change(el, { target: { value: next } });
    next = el.value;
    return next;
  });
}

it.each(["Value", "Min", "Max"])(
  "shows a converted %s exactly as typed",
  (name) => {
    render(<SpecFlipPanel />);
    const key = { Value: "value", Min: "lb", Max: "ub" }[name] as "value";
    expect(type(input(name), "80")).toEqual(["8", "80"]);
    expect(+draft()[key]! / (80 / 3.6)).toBeCloseTo(1, 12);
    expect(type(input(name), "80.50").at(-1)).toBe("80.50");
    fireEvent.change(input(name), { target: { value: "2.5e-1" } });
    expect(input(name).value).toBe("2.5e-1");
  },
);

it("returns to the model value after blur, a unit switch, Discard and a new projection", () => {
  render(<SpecFlipPanel />);
  const el = input("Value");
  type(el, "80.0");
  act(() => el.blur());
  expect(el.value).toBe("80");
  const typed = draft();
  fireEvent.change(screen.getByLabelText(/ unit$/), {
    target: { value: "mol/s" },
  });
  expect(el.value).toBe("22.2222");
  expect(draft()).toEqual(typed);

  type(el, "5.0");
  fireEvent.click(screen.getByText("Discard"));
  expect(el.value).toBe("10");

  type(el, "10.0");
  act(() =>
    setStudio({
      projection: {
        ...model,
        variables: [{ ...model.variables![0], value: 7 }],
      },
    }),
  );
  expect(el.value).toBe("7");
});

it("focuses without a draft or float noise, keeping meaningful digits", () => {
  for (const [value, shown] of [
    [287.99999999999994, "288"],
    [12.3456789012, "12.3456789012"],
  ] as const) {
    setStudio({
      displayUnits: { [flow]: "mol/s" },
      projection: { ...model, variables: [{ ...model.variables![0], value }] },
    });
    render(<SpecFlipPanel />);
    act(() => input("Value").focus());
    expect(input("Value").value).toBe(shown);
    act(() => input("Value").blur());
    expect(draft()).toBeUndefined();
    cleanup();
  }
});

it("does not remove a limit while its replacement is unfinished", async () => {
  render(<SpecFlipPanel />);
  type(input("Value"), "72");
  const max = input("Max");
  type(max, "1");
  // Browsers report unfinished text such as "1e" as an empty, bad input.
  Object.defineProperty(max, "validity", {
    configurable: true,
    value: { badInput: true },
  });
  fireEvent.change(max, { target: { value: "" } });
  expect(max.value).toBe("");
  fireEvent.keyDown(max, { key: "Enter" });
  await waitFor(() => expect(api.patch).toHaveBeenCalled());
  expect(vi.mocked(api.patch).mock.calls.map(([body]) => body)).toEqual([
    {
      expected_rev: 4,
      dry_run: true,
      ops: [{ op: "set_spec", target: flow, value: 20, fixed: true }],
    },
  ]);
  act(() => max.blur());
  expect(max.value).toBe("360");
});

it("tells an emptied limit from an unfinished one", () => {
  render(<SpecFlipPanel />);
  const max = input("Max");
  let badInput = false;
  Object.defineProperty(max, "validity", { get: () => ({ badInput }) });
  const report = (bad: boolean) => {
    badInput = bad;
    fireEvent.input(max, { target: { value: "" } });
  };
  act(() => max.focus());
  report(true); // "-"
  expect(draft()).toBeUndefined();
  report(false); // Backspace
  expect(draft()).toEqual({ ub: "" });
  report(true); // "-" again
  expect(draft()).toBeUndefined();
});
