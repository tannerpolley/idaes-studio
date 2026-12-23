import { expect, test, type Page } from "@playwright/test";
import { execFile, spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, readdir, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path, { join } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const run = promisify(execFile);
// An editable install elsewhere must not stand in for the checkout under test.
const root = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "../..",
);
const size = { width: 1366, height: 768 };
const screenshot = join(
  process.env.STUDIO_SCREENSHOT_DIR || "/tmp",
  "issue-33-legacy-hda-1366x768.png",
);
const transferId = "transfer__F101.liq_outlet__F102.inlet";
const heater = "energy__H101__heat_duty",
  flash = "energy__F102__heat_duty";
/** Starts and ends on the ports it joins, so every corner is drawn as saved. */
const route = [
  { x: 858, y: 360 },
  { x: 858, y: 130 },
  { x: 960, y: 130 },
  { x: 960, y: 256 },
  { x: 1000, y: 256 },
];
/** The template's canvas before it declared the transfer, then customized. */
const former = `canvas:
  positions:
    T_FEED: {x: 0, y: 360}
    M101: {x: 200, y: 360}
    H101: {x: 400, y: 360}
    R101: {x: 600, y: 360}
    F101: {x: 800, y: 360}
    S101: {x: 1000, y: 200}
    C101: {x: 600, y: 160}
    MEM101: {x: 1200, y: 200}
    C102: {x: 400, y: 0}
    FUEL: {x: 1400, y: 200}
    F102: {x: 1000, y: 520}
    BENZ: {x: 1200, y: 420}
    TOL_BOT: {x: 1200, y: 620}
  M101: {x: 180, y: 400}
  ${heater}: {x: 370, y: 490}
  ${flash}: {x: 1020, y: 660}
  stream_routes:
    a05: ${JSON.stringify(route)}
`;

async function projectFiles(project: string) {
  const files: Record<string, string> = {};
  for (const entry of await readdir(project, {
    recursive: true,
    withFileTypes: true,
  })) {
    const file = join(entry.parentPath, entry.name);
    if (entry.isFile() && !/\.idaes-studio|__pycache__/.test(file))
      files[path.relative(project, file)] = await readFile(file, "base64");
  }
  return files;
}

async function withServer(
  project: string,
  env: NodeJS.ProcessEnv,
  use: (url: string, model: () => Promise<any>) => Promise<void>,
) {
  const runtime = join(project, ".idaes-studio");
  await rm(join(runtime, "server.json"), { force: true });
  const server = spawn(
    "idaes-studio",
    ["serve", "--project", project, "--port", "0", "--no-open"],
    { env, stdio: ["ignore", "ignore", "inherit"] },
  );
  const stopped = once(server, "exit");
  try {
    const discovery = () =>
      readFile(join(runtime, "server.json"), "utf8").catch(() => "");
    await expect.poll(discovery, { timeout: 90_000 }).toBeTruthy();
    const { port } = JSON.parse(await discovery());
    const token = (await readFile(join(runtime, "token"), "utf8")).trim();
    const url = "http://127.0.0.1:" + port;
    await use(url + "/#token=" + token, async () => {
      const response = await fetch(url + "/api/model", {
        headers: { Authorization: "Bearer " + token },
      });
      expect(response.ok).toBe(true);
      return response.json();
    });
  } finally {
    if (server.exitCode === null) {
      server.kill("SIGTERM");
      await stopped;
    }
  }
}

const drawing = (page: Page) =>
  page.evaluate(() => ({
    nodes: Object.fromEntries(
      [...document.querySelectorAll<HTMLElement>(".react-flow__node")].map(
        (el) => {
          const m = new DOMMatrix(getComputedStyle(el).transform);
          return [el.dataset.id!, { x: m.e, y: m.f }];
        },
      ),
    ),
    edges: Object.fromEntries(
      [...document.querySelectorAll<HTMLElement>(".react-flow__edge")].flatMap(
        (el) => {
          const line = el.querySelector(
            "path.react-flow__edge-path, .transfer-edge .wall",
          );
          return line ? [[el.dataset.id!, line.getAttribute("d")!]] : [];
        },
      ),
    ),
    view: getComputedStyle(document.querySelector(".react-flow__viewport")!)
      .transform,
  }));
/** Waits for the layout and the fit that follows, then reads what is drawn. */
async function settled(page: Page) {
  let previous = "",
    same = 0;
  await expect
    .poll(
      async () => {
        const now = JSON.stringify(await drawing(page));
        same = now === previous ? same + 1 : 0;
        previous = now;
        return same;
      },
      { intervals: [120], timeout: 20_000 },
    )
    .toBeGreaterThanOrEqual(3);
  return drawing(page);
}

/** One transfer and 13 streams, with the saved route and duty labels in place. */
async function expectDrawing(page: Page) {
  await expect(page.locator("article.unit")).toHaveCount(13);
  await expect(page.locator(".energy-stream")).toHaveCount(6);
  await expect(page.locator(".transfer-edge")).toHaveCount(1);
  await expect(page.locator(".transfer-label")).toHaveText("Package transfer");
  await expect(page.locator(".transfer-label")).toBeInViewport({ ratio: 0.99 });
  await expect(page.locator(".react-flow__edge path[marker-end]")).toHaveCount(
    13,
  );
  const drawn = await settled(page);
  expect(Object.keys(drawn.edges)).toHaveLength(14);
  expect(drawn.edges).toHaveProperty([transferId]);
  expect(drawn.nodes[heater]).toEqual({ x: 370, y: 490 });
  expect(drawn.nodes[flash]).toEqual({ x: 1020, y: 660 });
  expect(drawn.nodes.M101).toEqual({ x: 180, y: 400 });
  expect(drawn.nodes.C102).toEqual({ x: 400, y: 0 });
  expect(drawn.edges.a05.match(/-?[\d.]+/g)!.map(Number)).toEqual(
    route.flatMap(({ x, y }) => [x, y]),
  );
  return drawn;
}

test("an older HDA project shows its transfer and keeps its layout", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });
  page.on("pageerror", (e) => errors.push(e.message));
  await page.setViewportSize(size);
  const temporary = await mkdtemp(join(tmpdir(), "studio-legacy-"));
  const project = join(temporary, "project");
  const env = {
    ...process.env,
    PYTHONPATH: root,
    IDAES_STUDIO_EXAMPLE_CACHE: join(temporary, "cache"),
  };
  try {
    await run(
      "idaes-studio",
      ["init", "--project", project, "--template", "hda_membrane"],
      { env },
    );
    const flowsheet = join(project, "flowsheet.yaml");
    const text = await readFile(flowsheet, "utf8");
    const legacy = text.replace(/^canvas:\n(?:[ -].*\n?)*/m, former);
    expect(legacy).toContain(former);
    expect(legacy).not.toContain("transfers");
    await writeFile(flowsheet, legacy);
    const original = await projectFiles(project);

    let saved = original,
      hash = "",
      moved = { x: 0, y: 0 };
    await withServer(project, env, async (url, model) => {
      await page.goto(url);
      const opened = await expectDrawing(page);
      expect(await projectFiles(project)).toEqual(original);
      await page.screenshot({ path: screenshot });
      const view = await model();
      hash = view.struct_hash;
      expect(Object.keys(view.topology.arcs)).toHaveLength(13);
      expect(view.topology.canvas.transfers).toHaveLength(1);
      console.log(
        "LEGACY opened " +
          JSON.stringify({
            view: opened.view,
            edges: Object.keys(opened.edges).length,
            transfer: opened.edges[transferId],
            a05: opened.edges.a05,
            dof: view.dof,
          }),
      );

      const box = (await page
        .locator('.react-flow__node[data-id="R101"] .symbol')
        .boundingBox())!;
      const x = box.x + box.width / 2,
        y = box.y + box.height / 2;
      await page.mouse.move(x, y);
      await page.mouse.down();
      await page.mouse.move(x + 30, y + 40, { steps: 8 });
      const [response] = await Promise.all([
        page.waitForResponse(/\/api\/patch$/),
        page.mouse.up(),
      ]);
      expect(response.ok()).toBe(true);
      moved = (await expectDrawing(page)).nodes.R101;
      expect(moved).not.toEqual(opened.nodes.R101);
      expect((await model()).struct_hash).toBe(hash);
      saved = await projectFiles(project);
      expect(
        Object.keys(saved).filter((name) => saved[name] !== original[name]),
      ).toEqual(["flowsheet.yaml"]);
      // The older project still leaves the declaration to the template.
      expect(await readFile(flowsheet, "utf8")).not.toContain("transfers");
      // Stop polling before the server goes away.
      await page.goto("about:blank");
    });

    await withServer(project, env, async (url, model) => {
      await page.goto(url);
      const reopened = await expectDrawing(page);
      expect(reopened.nodes.R101).toEqual(moved);
      const view = await model();
      expect(view.struct_hash).toBe(hash);
      expect(Object.keys(view.topology.arcs)).toHaveLength(13);
      await page.reload();
      expect((await expectDrawing(page)).nodes.R101).toEqual(moved);
      expect(await projectFiles(project)).toEqual(saved);
      await page.goto("about:blank");
    });
    expect(errors).toEqual([]);
  } finally {
    await rm(temporary, { recursive: true, force: true });
  }
});
