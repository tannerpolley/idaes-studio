import { expect, test, type Page } from "@playwright/test";
import { execFile, spawn } from "node:child_process";
import { once } from "node:events";
import { mkdir, mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path, { join } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const run = promisify(execFile);
test.describe.configure({ mode: "parallel" });
const screenshotDir = process.env.STUDIO_SCREENSHOT_DIR || "/tmp";
// An editable install elsewhere must not stand in for the checkout under test.
const root = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "../..",
);
const env = { ...process.env, PYTHONPATH: root };
const sizes = [
  { width: 1280, height: 800 },
  { width: 1366, height: 768 },
  { width: 1440, height: 900 },
  { width: 1920, height: 1080 },
];
const laptops = sizes.slice(0, 2);
const transferId = "transfer__F101.liq_outlet__F102.inlet";
type Point = { x: number; y: number };
type Studio = {
  url: string;
  api: (path: string, body?: unknown) => Promise<any>;
};

async function withStudio(
  page: Page,
  template: "hda_membrane" | "blank",
  use: (studio: Studio) => Promise<void>,
) {
  const project = await mkdtemp(join(tmpdir(), "studio-geometry-"));
  const args = ["--project", project];
  const errors: string[] = [];
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });
  page.on("pageerror", (e) => errors.push(e.message));
  await mkdir(screenshotDir, { recursive: true });
  await run("idaes-studio", ["init", ...args, "--template", template], { env });
  const server = spawn(
    "idaes-studio",
    ["serve", ...args, "--port", "0", "--no-open"],
    { env, stdio: ["ignore", "ignore", "inherit"] },
  );
  const stopped = once(server, "exit");
  try {
    const runtime = join(project, ".idaes-studio");
    await expect
      .poll(
        () => readFile(join(runtime, "server.json"), "utf8").catch(() => ""),
        { timeout: 90_000 },
      )
      .toBeTruthy();
    const { port } = JSON.parse(
      await readFile(join(runtime, "server.json"), "utf8"),
    );
    const token = (await readFile(join(runtime, "token"), "utf8")).trim();
    const url = "http://127.0.0.1:" + port;
    await use({
      url: url + "/#token=" + token,
      api: async (path, body) => {
        const response = await fetch(url + "/api/" + path, {
          method: body ? "POST" : "GET",
          headers: {
            Authorization: "Bearer " + token,
            "Content-Type": "application/json",
          },
          body: body && JSON.stringify(body),
        });
        expect(response.ok, path).toBe(true);
        return response.json();
      },
    });
    expect(errors).toEqual([]);
  } finally {
    if (server.exitCode === null) {
      server.kill("SIGTERM");
      await stopped;
    }
    await rm(project, { recursive: true, force: true });
  }
}

const viewport = (page: Page) =>
  page.locator(".react-flow__viewport").evaluate((el) => {
    const m = new DOMMatrix(getComputedStyle(el).transform);
    return { x: m.e, y: m.f, zoom: m.a };
  });
/** Waits out the resize debounce, the relayout and the fit that follows. */
async function settle(page: Page) {
  let previous = "",
    same = 0;
  await expect
    .poll(
      async () => {
        const now = JSON.stringify([await viewport(page), await paths(page)]);
        same = now === previous ? same + 1 : 0;
        previous = now;
        return same;
      },
      { intervals: [120], timeout: 20_000 },
    )
    .toBeGreaterThanOrEqual(3);
}
async function openHda(page: Page, url: string) {
  await page.goto(url);
  await expect(page.locator("article.unit")).toHaveCount(13);
  await expect(page.locator(".energy-stream")).toHaveCount(6);
  await settle(page);
}
async function solve(page: Page) {
  const button = page.getByRole("button", { name: "Run", exact: true });
  await button.click();
  await expect(page.locator(".status-strip")).toContainText("Converged", {
    timeout: 90_000,
  });
  await expect(button).toBeEnabled();
}
async function setTheme(page: Page, theme: "light" | "dark") {
  const workspace = page.locator(".workspace");
  if ((await workspace.getAttribute("data-theme")) !== theme)
    await page
      .getByRole("button", { name: "Toggle theme", exact: true })
      .click();
  await expect(workspace).toHaveAttribute("data-theme", theme);
}
async function setDrawer(page: Page, open: boolean) {
  const console = page.getByRole("navigation", { name: "Console" });
  const solver = console.getByRole("button", { name: "Solver", exact: true });
  if (open) await solver.click();
  else if ((await page.locator(".drawer .resize").count()) > 0)
    await console.getByRole("button", { name: "Toggle bottom drawer" }).click();
  await expect(page.locator(".drawer .resize")).toHaveCount(open ? 1 : 0);
  await settle(page);
}

/** Corner coordinates of every stream and transfer, in canvas units. */
const paths = (page: Page) =>
  page.locator(".react-flow__edge").evaluateAll((edges) =>
    Object.fromEntries(
      edges.flatMap((edge) => {
        const line = edge.querySelector(
          "path.react-flow__edge-path, .transfer-edge .wall",
        );
        return line
          ? [
              [
                (edge as HTMLElement).dataset.id!,
                line
                  .getAttribute("d")!
                  .match(/-?[\d.]+(?:e-?\d+)?/g)!
                  .map(Number),
              ],
            ]
          : [];
      }),
    ),
  );
function expectSamePaths(
  actual: Record<string, number[]>,
  expected: Record<string, number[]>,
) {
  expect(Object.keys(actual).sort()).toEqual(Object.keys(expected).sort());
  for (const [id, numbers] of Object.entries(expected)) {
    expect(actual[id], id).toHaveLength(numbers.length);
    numbers.forEach((n, i) =>
      expect(Math.abs(actual[id][i] - n), id).toBeLessThan(0.01),
    );
  }
}

/** Walks every drawn line and reports what it runs through or what is cut off. */
function measure(page: Page) {
  return page.evaluate(() => {
    const canvas = document
      .querySelector("main.canvas")!
      .getBoundingClientRect();
    const zoom = new DOMMatrix(
      getComputedStyle(document.querySelector(".react-flow__viewport")!)
        .transform,
    ).a;
    const items = [
      ...document.querySelectorAll<HTMLElement>(
        "article.unit .symbol, .unit-caption, .badges > *, .energy-stream, .transfer-label, button.stream",
      ),
    ]
      .map((el) => ({
        kind: el.className.toString().split(" ")[0],
        owner:
          el.closest<HTMLElement>(".react-flow__node")?.dataset.id ??
          el.getAttribute("aria-label") ??
          "",
        text: el.textContent,
        box: el.getBoundingClientRect(),
      }))
      .filter(({ box }) => box.width > 0);
    const edges = [
      ...document.querySelectorAll<HTMLElement>(".react-flow__edge"),
    ].map((edge) => {
      const line = edge.querySelector<SVGPathElement>(
        "path.react-flow__edge-path, .energy-edge path, .transfer-edge .wall",
      )!;
      return {
        id: edge.dataset.id!,
        name: edge.getAttribute("aria-label"),
        line,
      };
    });
    const hits = new Set<string>(),
      cut = new Set<string>();
    let samples = 0;
    for (const { id, name, line } of edges) {
      const matrix = line.getScreenCTM()!;
      const [prefix, unit] = id.split("__");
      const own = (item: (typeof items)[number]) =>
        prefix === "energy"
          ? item.kind === "symbol" && item.owner === unit
          : prefix === "transfer"
            ? item.kind === "transfer-label"
            : item.kind === "stream" && item.owner === name;
      const others = items.filter((item) => !own(item));
      const length = line.getTotalLength();
      for (let d = 0; d <= length; d += 2) {
        const p = line
          .getPointAtLength(Math.min(d, length))
          .matrixTransform(matrix);
        samples++;
        if (
          p.x < canvas.left ||
          p.x > canvas.right ||
          p.y < canvas.top ||
          p.y > canvas.bottom
        )
          cut.add(id + " line");
        for (const { kind, owner, box } of others)
          if (
            p.x > box.left + 0.5 &&
            p.x < box.right - 0.5 &&
            p.y > box.top + 0.5 &&
            p.y < box.bottom - 0.5
          )
            hits.add(`${id} x ${owner} ${kind}`);
      }
    }
    const labels = items.filter(({ kind }) => kind !== "symbol");
    const overlaps = labels.flatMap((a, i) =>
      labels
        .slice(i + 1)
        .filter(
          ({ box: b }) =>
            a.box.right > b.left + 0.5 &&
            b.right > a.box.left + 0.5 &&
            a.box.bottom > b.top + 0.5 &&
            b.bottom > a.box.top + 0.5,
        )
        .map((b) => `${a.owner} ${a.kind} <-> ${b.owner} ${b.kind}`),
    );
    const clips = items
      .filter(
        ({ box }) =>
          box.left < canvas.left - 0.5 ||
          box.right > canvas.right + 0.5 ||
          box.top < canvas.top - 0.5 ||
          box.bottom > canvas.bottom + 0.5,
      )
      .map(({ kind, owner }) => `${owner} ${kind}`);
    const readings = [
      ...document.querySelectorAll("article.unit footer"),
    ].filter(
      (el) =>
        el.getClientRects().length &&
        /\d °C · [\d.]+ bar$/.test(el.textContent ?? ""),
    ).length;
    return {
      zoom: Number(zoom.toFixed(3)),
      samples,
      edges: edges.length,
      hits: [...hits],
      clips: [...clips, ...cut],
      overlaps,
      readings,
    };
  });
}
type Expected = { clips?: boolean; readings?: number };
async function expectClear(page: Page, label: string, expected: Expected = {}) {
  await page.mouse.move(0, 0);
  const m = await measure(page);
  console.log(`GEOMETRY ${label}: ${JSON.stringify(m)}`);
  expect.soft(m.samples, label).toBeGreaterThan(m.edges * 5);
  expect.soft(m.hits, label).toEqual([]);
  expect.soft(m.overlaps, label).toEqual([]);
  if (expected.clips !== false) expect.soft(m.clips, label).toEqual([]);
  if (expected.readings != null)
    expect.soft(m.readings, label).toBe(expected.readings);
  return m;
}
async function shot(page: Page, name: string) {
  await page.screenshot({ path: join(screenshotDir, name + ".png") });
}
async function dragUnit(page: Page, id: string, dx: number, dy: number) {
  const symbol = page.locator(`.react-flow__node[data-id="${id}"] .symbol`);
  const box = (await symbol.boundingBox())!;
  const x = box.x + box.width / 2,
    y = box.y + box.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + dx, y + dy, { steps: 8 });
  const [saved] = await Promise.all([
    page.waitForResponse(/\/api\/patch$/),
    page.mouse.up(),
  ]);
  expect(saved.ok()).toBe(true);
  await settle(page);
}

for (const theme of ["light", "dark"] as const)
  test(`solved HDA keeps every path and label clear in the ${theme} theme`, async ({
    page,
  }) => {
    await withStudio(page, "hda_membrane", async ({ url }) => {
      await openHda(page, url);
      await setTheme(page, theme);
      for (const size of sizes) {
        await page.setViewportSize(size);
        // The panels open by default depend on the size at load.
        await page.reload();
        await expect(page.locator(".energy-stream")).toHaveCount(6);
        await solve(page);
        for (const state of ["closed", "open", "reclosed"]) {
          await setDrawer(page, state === "open");
          await expectClear(
            page,
            `solved ${size.width}x${size.height} ${theme} ${state}`,
            { readings: 13 },
          );
          if (state !== "reclosed")
            await shot(page, `hda-solved-${size.width}-${theme}-${state}`);
        }
      }
    });
  });

test("the package transfer is one read-only line that follows its equipment", async ({
  page,
}) => {
  await withStudio(page, "hda_membrane", async ({ url, api }) => {
    await page.setViewportSize(laptops[1]);
    await openHda(page, url);
    const transfer = page.locator(".transfer-edge");
    const badge = page.locator(".transfer-label");
    async function expectDrawing() {
      await expect(transfer).toHaveCount(1);
      await expect(badge).toHaveText("Package transfer");
      await expect(
        page.locator(".react-flow__edge path[marker-end]"),
      ).toHaveCount(13);
    }
    await expectDrawing();
    await expect(badge).toHaveAttribute(
      "title",
      "High-Pressure Flash → Benzene Flash\nLiquid leaves the High-Pressure Flash package and enters the Benzene Flash package. Set in model code.\nRead-only",
    );
    /** Both ends of the line sit on the ports they claim to join. */
    async function expectAttached() {
      const gaps = await page.evaluate((id) => {
        const line = document.querySelector<SVGPathElement>(
          `[data-id="${id}"] .wall`,
        )!;
        const head = document.querySelector<SVGPathElement>(
          `[data-id="${id}"] .head`,
        )!;
        const at = (path: SVGPathElement, d: number) =>
          path.getPointAtLength(d).matrixTransform(path.getScreenCTM()!);
        const zoom = line.getScreenCTM()!.a;
        return [
          ["F101", "liq_outlet", at(line, 0), 0.5, 1],
          ["F102", "inlet", at(head, 0), 0, 0.5],
        ].map(([unit, port, p, fx, fy]) => {
          const box = document
            .querySelector(
              `.react-flow__handle[data-nodeid="${unit}"][data-handleid="${port}"]`,
            )!
            .getBoundingClientRect();
          const point = p as DOMPoint;
          return (
            Math.hypot(
              box.left + box.width * (fx as number) - point.x,
              box.top + box.height * (fy as number) - point.y,
            ) / zoom
          );
        });
      }, transferId);
      for (const gap of gaps) expect(gap).toBeLessThan(1.5);
    }
    await expectAttached();

    const before = await api("model");
    await badge.click();
    await expect(
      page.locator(".react-flow__edge.selected, .react-flow__node.selected"),
    ).toHaveCount(0);
    await page.keyboard.press("Delete");
    const line = await transfer.locator(".wall").evaluate((el) => {
      const path = el as SVGPathElement;
      const p = path
        .getPointAtLength(path.getTotalLength() * 0.2)
        .matrixTransform(path.getScreenCTM()!);
      return { x: p.x, y: p.y };
    });
    await page.mouse.click(line.x, line.y);
    await page.mouse.dblclick(line.x, line.y);
    await page.keyboard.press("Delete");
    await expect(page.locator(".stream-popover")).toHaveCount(0);
    await expect(page.locator("article.unit")).toHaveCount(13);
    await expectDrawing();
    const after = await api("model");
    for (const key of ["rev", "dof", "struct_hash"])
      expect(after[key]).toEqual(before[key]);
    expect(after.topology.arcs).toEqual(before.topology.arcs);

    const tab = (name: string) =>
      page
        .getByRole("tablist", { name: "Workspace" })
        .getByRole("tab", { name, exact: true });
    await tab("Stream Table").click();
    await expect(page.locator(".matrix")).toContainText("Stream 13");
    await expect(page.locator(".matrix")).not.toContainText(/transfer/i);
    await tab("Flowsheet").click();
    await settle(page);

    const start = (await paths(page))[transferId];
    await dragUnit(page, "C102", -45, 20);
    await expectClear(page, "dragged C102", { clips: false });
    await dragUnit(page, "F102", 50, 25);
    await expectClear(page, "dragged F102", { clips: false });
    await expectAttached();
    const dragged = await paths(page);
    expect(dragged[transferId]).not.toEqual(start);
    await page.reload();
    await settle(page);
    await expectDrawing();
    expectSamePaths(await paths(page), dragged);
    await expectClear(page, "dragged and reloaded");

    const { zoom } = await viewport(page);
    const [saved] = await Promise.all([
      page.waitForResponse(/\/api\/patch$/),
      page.getByRole("button", { name: "Auto-Layout" }).click(),
    ]);
    expect(saved.ok()).toBe(true);
    // The new layout is wider, so the view must fit it again.
    await expect
      .poll(async () => (await viewport(page)).zoom)
      .toBeLessThan(zoom - 0.05);
    await settle(page);
    await expectClear(page, "auto-layout");
    const arranged = await paths(page);
    await page.reload();
    await settle(page);
    await expectDrawing();
    await expectAttached();
    expectSamePaths(await paths(page), arranged);
    await expectClear(page, "auto-layout reloaded");

    // The user's own view holds until the window next changes size.
    await page.locator(".react-flow__controls-zoomin").click();
    await page.mouse.move(500, 400);
    await page.mouse.down({ button: "middle" });
    await page.mouse.move(560, 430, { steps: 5 });
    await page.mouse.up({ button: "middle" });
    await settle(page);
    const own = await viewport(page);
    await setTheme(page, "dark");
    await page.waitForTimeout(600);
    expect(await viewport(page)).toEqual(own);
    await page.setViewportSize(laptops[0]);
    await settle(page);
    expect((await viewport(page)).zoom).toBeLessThan(own.zoom);
  });
});

test("layouts saved by earlier versions stay clear", async ({ page }) => {
  await withStudio(page, "hda_membrane", async ({ url, api }) => {
    const former: Record<string, Point> = {
      C102: { x: 400, y: 0 },
      F102: { x: 1000, y: 520 },
      BENZ: { x: 1200, y: 420 },
      TOL_BOT: { x: 1200, y: 620 },
    };
    const { rev } = await api("model");
    await api("patch", {
      expected_rev: rev,
      ops: [{ op: "update_canvas_layout", layout: former }],
    });
    await openHda(page, url);
    await expect(page.locator(".transfer-edge")).toHaveCount(1);
    await expect(page.locator('.react-flow__node[data-id="C102"]')).toHaveCSS(
      "transform",
      "matrix(1, 0, 0, 1, 400, 0)",
    );
    for (const size of laptops) {
      await page.setViewportSize(size);
      for (const open of [false, true]) {
        await setDrawer(page, open);
        await expectClear(
          page,
          `former ${size.width}x${size.height} ${open ? "open" : "closed"}`,
        );
      }
    }
  });
});

test("other models show no transfer and stay clear", async ({ page }) => {
  test.setTimeout(300_000);
  await withStudio(page, "blank", async ({ url, api }) => {
    await page.setViewportSize(laptops[0]);
    for (const id of ["btx_demo", "supercritical_boiler"]) {
      await api("examples/load", { id });
      await page.goto("about:blank");
      await page.goto(url);
      await expect(page.locator("article.unit").first()).toBeVisible();
      await settle(page);
      await expect(page.locator(".transfer-edge, .transfer-label")).toHaveCount(
        0,
      );
      await expectClear(page, id);
      await shot(page, id.replaceAll("_", "-") + "-1280-light");
    }
  });
});
