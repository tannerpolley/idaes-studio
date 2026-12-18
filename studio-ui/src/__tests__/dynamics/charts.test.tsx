import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type uPlot from "uplot";
import { StripCharts } from "../../panels/dynamics/StripCharts";
import { run } from "./fixture";

const plots: Plot[] = [];
class Plot {
  cursor = { idx: 1, left: 12 };
  select = { left: 5, width: 15 };
  setData = vi.fn();
  setCursor = vi.fn();
  setScale = vi.fn();
  setSelect = vi.fn();
  destroy = vi.fn();
  valToPos = (v: number) => v / 2;
  posToVal = (v: number) => v * 2;
  constructor(public options: uPlot.Options) {
    plots.push(this);
  }
}
vi.mock("uplot", () => ({ default: Plot }));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  plots.length = 0;
});
it("links sample readouts, horizontal range and reset across live plots", async () => {
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(450);
  const disconnect = vi.fn();
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect = disconnect;
    },
  );
  const panel = render(<StripCharts run={run} />);
  await waitFor(() => expect(plots).toHaveLength(2));
  const [a, b] = plots;
  expect(a.options.axes![0].label).toBe("Time (s)");
  expect(screen.getByText("┆ Disturbance")).toBeTruthy();
  panel.rerender(
    <StripCharts
      run={{ ...run, dynamic: { ...run.dynamic, disturbances: [] } }}
    />,
  );
  expect(screen.queryByText("┆ Disturbance")).toBeNull();
  expect(a.setData).toHaveBeenCalledWith([
    run.time,
    run.series[0].values,
    [308.15, 308.15, 308.15, 308.15],
  ]);
  expect(b.setData.mock.calls[0][0].slice(2)).toEqual([
    [0, 0, 0, 0],
    [50000, 50000, 50000, 50000],
  ]);
  act(() => a.options.hooks!.setCursor![0]!(a as unknown as uPlot));
  expect(b.setCursor).toHaveBeenCalledWith({ left: 12, top: 0 }, false);
  expect(screen.getByText("Time · 20 s")).toBeTruthy();
  expect(screen.getByText("25000 W")).toBeTruthy();
  act(() => a.options.hooks!.setSelect![0]!(a as unknown as uPlot));
  for (const p of plots)
    expect(p.setScale).toHaveBeenLastCalledWith("x", { min: 10, max: 40 });
  panel.rerender(
    <StripCharts
      run={{
        ...run,
        status: "converged",
        time: [...run.time, 80],
        series: run.series.map((t) => ({
          ...t,
          values: [...t.values, t.values[0]],
        })),
        metrics: [
          {
            controller_id: "pid",
            peak_deviation: 0.45,
            overshoot: 0.45,
            settling_time: null,
          },
        ],
      }}
    />,
  );
  expect(plots).toHaveLength(2);
  expect(screen.getByText("Unsettled")).toBeTruthy();
  for (const p of plots)
    expect(p.setData.mock.lastCall![0][0]).toEqual([0, 20, 40, 60, 80]);
  fireEvent.click(screen.getByText("Reset Zoom"));
  for (const p of plots)
    expect(p.setScale).toHaveBeenLastCalledWith("x", { min: 0, max: 80 });
  panel.unmount();
  expect(disconnect).toHaveBeenCalledTimes(2);
  for (const p of plots) expect(p.destroy).toHaveBeenCalledOnce();
});

it("preserves formulas and formats concentration units across strip readouts and tables", () => {
  const { container } = render(
    <StripCharts
      run={{
        ...run,
        series: [
          {
            ...run.series[0],
            label: "Inlet conc_mol_comp (NaOH)",
            units: "mol/m**3",
          },
          ...["NaOH", "H2O", "NaCl", "HCl", "Energy"].map((label) => ({
            ...run.series[1],
            id: label,
            kind: "holdup" as const,
            label,
            units: label === "Energy" ? "J" : "mol",
          })),
        ],
        metrics: [
          {
            controller_id: "pid",
            peak_deviation: 1,
            overshoot: 2,
            settling_time: null,
          },
        ],
      }}
    />,
  );
  for (const label of [
    "NaOH",
    "H2O",
    "NaCl",
    "HCl",
    "Inlet Concentration (NaOH)",
  ])
    expect(
      screen.getByText("Tank · " + label, { selector: "strong" }),
    ).toBeTruthy();
  for (const text of [
    "308.2 mol/m³",
    "┅ Setpoint 308.15 mol/m³",
    "Peak deviation 1 mol/m³",
    "Overshoot 2 mol/m³",
    "Value (mol/m³)",
    "Value (J)",
  ])
    expect(screen.getByText(text)).toBeTruthy();
  expect(screen.getAllByText("Value (mol)")).toHaveLength(4);
  expect(container.textContent).not.toMatch(/Na Oh|m\*\*3/);
});
