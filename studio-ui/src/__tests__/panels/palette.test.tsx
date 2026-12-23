import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import PalettePanel from "../../panels/PalettePanel";
import * as build from "../../state/build";
import { api } from "../../api/http";
import type { CatalogEntry } from "../../api/contracts";
import {
  initialState,
  setStudio,
  useStudioStore,
} from "../../state/studioStore";

const feed: CatalogEntry = {
  type_id: "idaes.models.unit_models.feed:Feed",
  kind: "unit",
  name: "Feed",
  description: "Standard Feed Block Class",
};
const btx: CatalogEntry = {
  type_id: "idaes.models.properties.btx:BTXParameterBlock",
  kind: "property",
  name: "BTXParameterBlock",
};
const base = { rev: 1, state_seq: 1, dof: 0, struct_hash: "x" };
const button = (name: RegExp | string) =>
  screen.getByRole("button", { name }) as HTMLButtonElement;

beforeEach(() => {
  vi.spyOn(api, "catalog").mockImplementation(async (body) => ({
    total: 1,
    entries:
      body?.detail === "full"
        ? [{ ...feed, ports: ["outlet"], config: { options: [] } }]
        : [feed, btx],
  }));
  setStudio({ projection: { ...base, topology: { units: {} } }, rev: 1 });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  setStudio(initialState, true);
});
function withPackages() {
  setStudio({
    manifest: {
      rev: 1,
      struct_hash: "x",
      units: [],
      property_packages: ["gas", "bt_vle"].map((name) => ({
        name,
        type_id: "x:GenericParameterBlock",
        components: [],
        phases: [],
      })),
    },
  } as never);
}

it("blocks equipment without a property package and points to thermodynamics", async () => {
  const add = vi.spyOn(build, "addCatalogItem").mockResolvedValue("p1");
  render(<PalettePanel />);
  const item = (await screen.findByRole("button", {
    name: "Feed Stream",
  })) as HTMLButtonElement;
  expect(item.disabled).toBe(true);
  expect(item.draggable).toBe(false);
  screen.getByText("Add a property package to place equipment");
  expect(screen.queryByLabelText("Property package")).toBeNull();
  // Adding the package itself must stay possible.
  fireEvent.change(screen.getByLabelText("Search catalog"), {
    target: { value: "xylene" },
  });
  fireEvent.click(button(/Xylene/));
  await waitFor(() => expect(add).toHaveBeenCalledWith(btx));
  fireEvent.click(button("Compounds & Thermodynamics"));
  expect(useStudioStore.getState().activeCenterTab).toBe(
    "Compounds & Thermodynamics",
  );
});
it("chooses the active package and adds equipment once per click", async () => {
  let finish!: (name: string) => void;
  const add = vi
    .spyOn(build, "addCatalogItem")
    .mockReturnValue(new Promise((resolve) => (finish = resolve)));
  withPackages();
  render(<PalettePanel />);
  const item = (await screen.findByRole("button", {
    name: "Feed Stream",
  })) as HTMLButtonElement;
  fireEvent.change(screen.getByLabelText("Property package"), {
    target: { value: "bt_vle" },
  });
  expect(useStudioStore.getState().activePackage).toBe("bt_vle");
  expect(item.disabled).toBe(false);
  fireEvent.click(item);
  fireEvent.click(item);
  expect(add).toHaveBeenCalledExactlyOnceWith(feed);
  finish("Feed1");
  await waitFor(() => expect(item.hasAttribute("aria-busy")).toBe(false));
});
it("describes equipment by name, ports and packages, never by its docstring", async () => {
  withPackages();
  render(<PalettePanel />);
  const item = await screen.findByRole("button", { name: "Feed Stream" });
  expect(item.title).toBe("Feed Stream\nNeeds property package");
  fireEvent.focus(item);
  await waitFor(() =>
    expect(item.title).toBe(
      "Feed Stream\nPorts: Outlet\nNeeds property package",
    ),
  );
});
