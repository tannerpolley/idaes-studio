import {
  expect,
  test as base,
  type Locator,
  type Page,
} from "@playwright/test";
import { execFile, spawn } from "node:child_process";
import { once } from "node:events";
import { mkdir, mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { promisify } from "node:util";

const run = promisify(execFile);
const screenshotDir = process.env.STUDIO_SCREENSHOT_DIR || "/tmp";
const BANNED_TEXT =
  /\bMCP\b|\bJSON\b|\bAPI\b|\bschema\b|\bendpoint\b|\bpatch\b|\bop\b|fs\.|m\.dual|properties\[0|T_FEED|TOL_BOT|\ba0\d\b|idaes\.models|StoichiometricReactor|GenericParameterBlock|_unit\b/;
const RAW_ERROR_TEXT =
  /\{\s*"[a-z_]+"\s*:|\b(?:400|404|409|422|500)\s*(?:\{|Unprocessable|Bad Request|Internal Server)/i;

const agent = `
import asyncio, sys
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from mcp_types import Implementation
from pathlib import Path

async def main():
    token = Path(sys.argv[2]).read_text().strip()
    transport = StreamableHttpTransport(sys.argv[1], headers={"Authorization": "Bearer " + token})
    async with Client(transport, client_info=Implementation(name="s9-editor", version="1")) as client:
        result = await client.call_tool("snapshot_manage", {"action":"save", "name":"browser"})
        assert result.structured_content["snapshots"]

asyncio.run(main())
`;

async function assertNoBannedText(page: Page) {
  await expect(page.locator("body")).not.toContainText(BANNED_TEXT);
}

async function assertNoRawErrorText(page: Page) {
  await expect(page.locator("body")).not.toContainText(RAW_ERROR_TEXT);
}

async function setTheme(page: Page, theme: "light" | "dark") {
  const workspace = page.locator(".workspace");
  if ((await workspace.getAttribute("data-theme")) !== theme) {
    await page
      .getByRole("button", { name: "Toggle theme", exact: true })
      .click();
    await expect(workspace).toHaveAttribute("data-theme", theme);
  }
}

async function startStudioServer(project: string, requestedPort = 0) {
  const runtime = join(project, ".idaes-studio");
  const discovery = join(runtime, "server.json");
  await rm(discovery, { force: true }).catch(() => {});
  const server = spawn(
    "idaes-studio",
    [
      "serve",
      "--project",
      project,
      "--port",
      String(requestedPort),
      "--no-open",
    ],
    { stdio: ["ignore", "ignore", "inherit"] },
  );
  const stopped = once(server, "exit");
  try {
    await expect
      .poll(
        async () => {
          if (server.exitCode !== null) {
            throw new Error(
              `idaes-studio serve exited early (${server.exitCode})`,
            );
          }
          return readFile(discovery, "utf8").catch(() => "");
        },
        {
          timeout: 90_000,
        },
      )
      .toBeTruthy();
    const { port } = JSON.parse(await readFile(discovery, "utf8")) as {
      port: number;
    };
    const tokenFile = join(runtime, "token");
    const token = (await readFile(tokenFile, "utf8")).trim();
    const url = "http://127.0.0.1:" + port;
    return {
      url,
      port,
      tokenFile,
      token,
      stop: async () => {
        if (server.exitCode === null) {
          server.kill("SIGTERM");
          await stopped;
        }
        await rm(discovery, { force: true }).catch(() => {});
      },
    };
  } catch (err) {
    if (server.exitCode === null) {
      server.kill("SIGTERM");
      await stopped;
    }
    throw err;
  }
}

async function historyEdit(
  page: Page,
  url: string,
  action: "undo" | "redo",
  button: Locator,
) {
  const [response] = await Promise.all([
    page.waitForResponse(url + "/api/" + action, { timeout: 60_000 }),
    button.click(),
  ]);
  expect(response.ok()).toBe(true);
  expect(await response.json()).toMatchObject({ ok: true });
}

async function waitForStableNode(node: Locator) {
  let previous: Awaited<ReturnType<Locator["boundingBox"]>> = null;
  await expect
    .poll(
      async () => {
        const current = await node.boundingBox();
        const stable =
          current &&
          previous &&
          Math.abs(current.x - previous.x) < 0.5 &&
          Math.abs(current.y - previous.y) < 0.5;
        previous = current;
        return stable;
      },
      { intervals: [200], timeout: 15_000 },
    )
    .toBe(true);
}

const test = base.extend<{
  studio: { url: string; tokenFile: string; token: string; project: string };
}>({
  studio: async ({ page }, use) => {
    await mkdir(screenshotDir, { recursive: true });
    const project = await mkdtemp(join(tmpdir(), "studio-hda-"));
    await run("idaes-studio", [
      "init",
      "--project",
      project,
      "--template",
      "hda_membrane",
    ]);
    const srv = await startStudioServer(project);
    try {
      const errors: string[] = [];
      page.on("console", (m) => {
        if (m.type() === "error") errors.push(m.text());
      });
      page.on("pageerror", (e) => errors.push(e.message));
      await page.goto(srv.url + "/#token=" + srv.token);

      await use({
        url: srv.url,
        tokenFile: srv.tokenFile,
        token: srv.token,
        project,
      });
      expect(errors).toEqual([]);
    } finally {
      await srv.stop();
      await rm(project, { recursive: true, force: true });
    }
  },
});

test("HDA flowsheet, live spec flip, convergence and agent activity", async ({
  page,
  studio: { url, tokenFile, token },
}) => {
  // History edits start a fresh kernel and restore the checkpoint before
  // the browser can refresh the canvas. Check that transaction separately.
  async function historyEdit(action: "undo" | "redo", button: Locator) {
    const [response] = await Promise.all([
      page.waitForResponse(url + "/api/" + action, { timeout: 60_000 }),
      button.click(),
    ]);
    expect(response.ok()).toBe(true);
    expect(await response.json()).toMatchObject({ ok: true });
  }

  const units = page.locator("article.unit");
  await expect(units).toHaveCount(13);
  for (const name of [
    "Toluene Feed",
    "Feed Mixer",
    "Reactor Preheater",
    "HDA Reactor",
    "High-Pressure Flash",
    "Purge Splitter",
    "Recycle Compressor",
    "H₂ Membrane",
    "Permeate Compressor",
    "Fuel Gas Purge",
    "Benzene Flash",
    "Benzene Product",
    "Toluene Bottoms",
  ]) {
    await expect(units.getByText(name, { exact: true })).toBeVisible();
  }
  await expect(page.locator(".react-flow__edge path[marker-end]")).toHaveCount(
    13,
  );
  await expect(page.locator(".dof")).toHaveText(
    "Degrees of Freedom: 0 (Ready)",
  );
  await expect(page.locator(".unit-residual-ring")).toHaveCount(0);
  await expect(page.locator(".workspace")).toHaveAttribute(
    "data-theme",
    "light",
  );
  await assertNoBannedText(page);
  await expect(page.locator(".specifications")).toContainText(
    "Toluene Molar Flow",
  );

  await page.setViewportSize({ width: 1920, height: 1080 });
  const palette = page.getByRole("button", { name: "Palette", exact: true });
  if ((await palette.getAttribute("aria-pressed")) !== "true") {
    await palette.click();
  }
  await expect(page.locator(".catalog-group")).toHaveCount(9);
  const search = page.getByRole("searchbox", { name: "Search catalog" });
  await search.fill("stirred-tank");
  await expect(
    page.getByRole("button", { name: "Continuous Stirred-Tank Reactor" }),
  ).toBeVisible();
  await search.clear();
  await expect(page.locator(".catalog-group")).toHaveCount(9);
  await expect(
    page.getByRole("button", { name: "Stream Mixer" }),
  ).toBeVisible();
  await assertNoBannedText(page);
  await expect
    .poll(async () =>
      units
        .getByText("High-Pressure Flash")
        .evaluate(
          (el) =>
            el.getBoundingClientRect().right <=
            document.querySelector(".inspector")!.getBoundingClientRect().left,
        ),
    )
    .toBe(true);
  await page.screenshot({
    path: join(screenshotDir, "studio-proper-palette.png"),
  });
  await palette.click();

  await units
    .filter({ has: page.getByText("Toluene Feed", { exact: true }) })
    .click();
  await page
    .getByRole("button", { name: "Calculation Parameters", exact: true })
    .click();
  await expect(page.locator(".inspector header")).toHaveText("Toluene Feed");
  await page.screenshot({
    path: join(screenshotDir, "studio-proper-specs.png"),
  });

  await page
    .getByLabel("Toluene Molar Flow specification", { exact: true })
    .selectOption("Calculated");
  await expect(page.getByText("Degrees of Freedom 0 → 1")).toBeVisible();
  const commit = page.getByRole("button", { name: "Commit", exact: true });
  await expect(commit).toBeEnabled();
  const start = performance.now();
  await commit.click();
  await expect(page.locator(".dof")).toHaveText(
    "Degrees of Freedom: +1 (Underspecified)",
    {
      timeout: 1000,
    },
  );
  const latency = performance.now() - start;
  console.log("Spec flip latency (ms)", latency);
  expect(latency).toBeLessThan(1000);
  await expect(
    units
      .filter({ has: page.getByText("Feed Mixer", { exact: true }) })
      .locator(".badges .uc"),
  ).toBeVisible();
  await page.screenshot({
    path: join(screenshotDir, "studio-bw-specflip.png"),
  });

  await historyEdit(
    "undo",
    page.getByRole("button", { name: "Undo", exact: true }),
  );
  await expect(page.locator(".dof")).toHaveText(
    "Degrees of Freedom: 0 (Ready)",
  );

  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.locator(".convergence .uplot canvas")).toBeVisible({
    timeout: 60_000,
  });
  await expect(
    page.getByRole("button", { name: "Run", exact: true }),
  ).toBeEnabled();

  await page.getByText("Activity", { exact: true }).click();
  await run(
    process.env.VENV_PY ??
      (process.env.VIRTUAL_ENV
        ? join(process.env.VIRTUAL_ENV, "bin", "python")
        : "python"),
    ["-c", agent, url + "/mcp", tokenFile],
  );
  await expect(page.locator(".agent")).toHaveText("AI Assistant");
  await expect(
    page.locator(".entry strong").filter({ hasText: "AI Assistant" }).first(),
  ).toBeVisible();

  // Workstation chrome & Status Bar checks
  await expect(page.locator('.menubar [role="menuitem"]')).toHaveCount(7);
  await expect(
    page.getByRole("tablist", { name: "Simulator" }).getByRole("tab"),
  ).toHaveCount(7);
  const centerTabs = page
    .getByRole("tablist", { name: "Workspace" })
    .getByRole("tab");
  await expect(centerTabs).toHaveCount(7);

  const unitSelect = page.locator(
    '.statusbar select[aria-label="Unit System"]',
  );
  await expect(unitSelect).toHaveValue("Metric");
  await expect(unitSelect.locator("option:checked")).toHaveText(
    "Metric (bar, °C)",
  );

  // Compounds & Thermodynamics
  await centerTabs.filter({ hasText: "Compounds & Thermodynamics" }).click();
  const center = page.locator(".center");
  for (const text of [
    "Toluene",
    "Benzene",
    "Hydrogen",
    "Methane",
    "Peng–Robinson",
  ]) {
    await expect(center).toContainText(text);
  }
  await assertNoBannedText(page);
  await page.screenshot({
    path: join(screenshotDir, "studio-ws-compounds.png"),
  });

  // Stream Table & Unit System switch
  await centerTabs.filter({ hasText: "Stream Table" }).click();
  await expect(page.locator(".matrix thead th button")).toHaveCount(13);
  await unitSelect.selectOption("Field");
  await expect(center).toContainText("psia");
  await expect(center).toContainText("°F");
  await assertNoBannedText(page);
  await page.screenshot({
    path: join(screenshotDir, "studio-ws-streams.png"),
  });
  await unitSelect.selectOption("Metric");
  await expect(unitSelect.locator("option:checked")).toHaveText(
    "Metric (bar, °C)",
  );

  // Flowsheet: energy streams + Property Editor Thermal & Results
  await centerTabs.filter({ hasText: "Flowsheet" }).click();
  const manifestRes = await page.request.get(url + "/api/manifest", {
    headers: { Authorization: "Bearer " + token },
  });
  expect(manifestRes.ok()).toBe(true);
  const manifest = (await manifestRes.json()) as {
    units: Array<{ energy?: unknown[] }>;
  };
  const energyCount = manifest.units.reduce(
    (n, u) => n + (u.energy?.length ?? 0),
    0,
  );
  expect(energyCount).toBeGreaterThan(0);
  await expect(page.locator(".energy-stream")).toHaveCount(energyCount);
  await expect(page.locator(".react-flow__edge path[marker-end]")).toHaveCount(
    13,
  );

  await units
    .filter({ has: page.getByText("Reactor Preheater", { exact: true }) })
    .click();
  await page
    .getByRole("navigation", { name: "Property Editor" })
    .getByRole("button", { name: "Thermal & Results", exact: true })
    .click();
  await expect(page.locator(".inspector")).toContainText("Heat Duty");
  await assertNoBannedText(page);
  await page.screenshot({
    path: join(screenshotDir, "studio-ws-property-editor.png"),
  });

  // Build with AI
  await page
    .getByRole("tablist", { name: "Simulator" })
    .getByRole("tab", { name: "AI Assistant" })
    .click();
  await page
    .locator(".ribbon")
    .getByRole("button", { name: "Build with AI" })
    .click();
  const aiDrawer = page.locator(".ai-drawer");
  await expect(aiDrawer).toBeVisible();
  await aiDrawer.getByLabel("Planner").selectOption("builtin");
  await aiDrawer
    .getByLabel("Describe the change")
    .fill("Add a cooler after the Recycle Compressor");
  await aiDrawer.getByRole("button", { name: "Create Plan" }).click();
  await expect(aiDrawer).toContainText("Engineering Assumptions");
  await expect(aiDrawer).toContainText(
    "Degrees of Freedom after build: 0 (Ready)",
  );
  await assertNoBannedText(page);
  await page.screenshot({
    path: join(screenshotDir, "studio-ws-build-plan.png"),
  });

  await aiDrawer.getByLabel("Cooler heat duty", { exact: true }).fill("-100");
  const buildBtn = aiDrawer.getByRole("button", {
    name: "Build",
    exact: true,
  });
  await expect(buildBtn).toBeEnabled({ timeout: 15_000 });
  await buildBtn.click();
  await expect(units).toHaveCount(14, { timeout: 15_000 });
  await expect(page.locator(".dof")).toHaveText(
    "Degrees of Freedom: 0 (Ready)",
  );
  await assertNoBannedText(page);
  await page.screenshot({
    path: join(screenshotDir, "studio-ws-build-done.png"),
  });

  await historyEdit(
    "undo",
    aiDrawer.getByRole("button", { name: "Undo Build" }),
  );
  await expect(units).toHaveCount(13, { timeout: 15_000 });

  await page.getByRole("menuitem", { name: "Edit" }).click();
  await historyEdit("redo", page.getByRole("menuitem", { name: "Redo" }));
  await expect(units).toHaveCount(14, { timeout: 15_000 });

  await page.getByRole("menuitem", { name: "Edit" }).click();
  await historyEdit("undo", page.getByRole("menuitem", { name: "Undo" }));
  await expect(units).toHaveCount(13, { timeout: 15_000 });

  // Close AI drawer before responsive layout checks
  await page.locator(".statusbar .ai-badge").click();
  await expect(aiDrawer).toBeHidden();

  const drawerGrip = page.getByRole("separator", { name: "Drawer height" });
  if (await drawerGrip.isVisible())
    await page.getByRole("button", { name: "Toggle bottom drawer" }).click();
  await expect(drawerGrip).toBeHidden();

  // Responsive zero-overflow checks
  for (const [width, height] of [
    [1024, 768],
    [1280, 720],
    [1440, 900],
    [1920, 1080],
  ] as const) {
    await page.setViewportSize({ width, height });
    await expect(page.locator(".command .brand span")).toBeVisible();
    await expect(page.locator(".command .agent span")).toBeVisible();
    await expect
      .poll(async () =>
        page.evaluate(() => {
          const doc = document.documentElement;
          const chromeOk = [
            ".menubar",
            ".command",
            ".ribbon",
            ".statusbar",
          ].every((sel) => {
            const el = document.querySelector(sel);
            return el ? el.scrollWidth <= el.clientWidth : false;
          });
          return (
            doc.scrollWidth <= window.innerWidth &&
            doc.scrollHeight <= window.innerHeight &&
            chromeOk
          );
        }),
      )
      .toBe(true);
    await assertNoBannedText(page);
    await expect(
      page.getByRole("button", { name: "Auto-Layout" }),
    ).toBeVisible();
    await page.screenshot({
      path: join(screenshotDir, `studio-ws-${width}.png`),
    });
  }

  const catalog = page.waitForResponse((r) =>
    r.url().endsWith("/api/examples"),
  );
  await centerTabs.filter({ hasText: "Examples" }).click();
  const { examples } = await (await catalog).json();
  const demo = examples.find((e: { id: string }) => e.id === "btx_demo");
  const gallery = page.getByRole("tabpanel", { name: "Examples" });
  const card = gallery.getByRole("article").filter({ hasText: demo.title });
  await expect(card).toBeVisible();
  await expect(
    gallery.getByRole("heading", { level: 2, name: /^IDAES \d+$/ }),
  ).toBeVisible();
  await expect(
    gallery
      .getByRole("heading", { level: 3, name: /^Chemical Processes \d+$/i })
      .first(),
  ).toBeVisible();
  if (demo.preview) {
    await expect
      .poll(() =>
        card
          .locator("img")
          .evaluate((img: HTMLImageElement) => img.naturalWidth),
      )
      .toBeGreaterThan(0);
  }
  await assertNoBannedText(page);
  for (const width of [1024, 1280, 1440, 1920]) {
    await page.setViewportSize({
      width,
      height: width === 1920 ? 1080 : 768,
    });
    await expect
      .poll(() =>
        gallery
          .locator(".slot")
          .evaluate(
            (el) =>
              el.scrollWidth <= el.clientWidth &&
              document.documentElement.scrollWidth <= innerWidth,
          ),
      )
      .toBe(true);
  }
  await page.screenshot({
    path: join(screenshotDir, "studio-ws-examples.png"),
  });
  const loaded = page.waitForResponse((r) =>
    r.url().endsWith("/api/examples/load"),
  );
  await card.getByRole("button", { name: "Open Example" }).click();
  const result = await (await loaded).json();
  expect(result.id).toBe("btx_demo");
  await expect(centerTabs.filter({ hasText: "Flowsheet" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await expect(units).not.toHaveCount(13);
  await expect(units.first()).toBeVisible();
  if (result.solved)
    await expect(page.locator(".status-solve")).toHaveText("Solver: Converged");
  await assertNoBannedText(page);
});

async function drag(page: Page, x: number, y: number, dx: number, dy: number) {
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + dx, y + dy, { steps: 12 });
  await page.mouse.up();
}

test("HDA dock sizing, initialization and model cross-navigation", async ({
  page,
  studio,
}) => {
  const button = (name: string) =>
    page.getByRole("button", { name, exact: true });
  const shot = async (name: string) => {
    await assertNoBannedText(page);
    await page.mouse.move(0, 0);
    await page.screenshot({ path: join(screenshotDir, name + ".png") });
  };
  const inspector = page.locator(".inspector");
  const left = page.getByRole("separator", { name: "Resize left panel" });
  const right = page.getByRole("separator", { name: "Resize right panel" });
  const palette = button("Palette");
  async function openPalette() {
    if ((await palette.getAttribute("aria-pressed")) !== "true")
      await palette.click();
    await expect(left).toBeVisible();
  }
  await setTheme(page, "light");
  await expect(page.locator("article.unit")).toHaveCount(13);
  await expect(inspector.locator("header")).toHaveText("Flowsheet");
  await button("Inlet / Outlet Streams").click();
  const property = inspector.getByRole("columnheader", { name: "Property" });
  await expect(property).toBeVisible();
  for (const width of [360, 280]) {
    if (width === 280) await right.press("Home");
    await expect(inspector).toHaveCSS("width", width + "px");
    expect(
      await property.evaluate(
        (el) =>
          el.getBoundingClientRect().width /
          parseFloat(getComputedStyle(el).fontSize),
      ),
    ).toBeGreaterThanOrEqual(9);
    const nav = inspector.locator("nav");
    await expect(nav.getByRole("button")).toHaveCount(5);
    expect(
      await nav.evaluate((el) =>
        [el, ...el.querySelectorAll("button")]
          .filter((e) => e.scrollWidth > e.clientWidth)
          .map((e) => e.textContent),
      ),
    ).toEqual([]);
    if (width === 360) {
      await shot("01-inspector-streams-light");
      await setTheme(page, "dark");
    } else await shot("02-inspector-streams-dark");
  }
  await right.press("Enter");
  await openPalette();
  for (const [grip, dx] of [
    [left, 60],
    [right, -100],
  ] as const) {
    const box = (await grip.boundingBox())!;
    await drag(page, box.x + box.width / 2, box.y + box.height / 2, dx, 0);
  }
  async function resized() {
    await expect(page.locator(".rail > section")).toHaveCSS("width", "320px");
    await expect(inspector).toHaveCSS("width", "460px");
  }
  await resized();
  await shot("03-resized-docks-dark");
  await page.reload();
  await expect(page).toHaveURL(studio.url + "/");
  await openPalette();
  await resized();
  await left.press("Enter");
  await right.press("Enter");
  await expect(page.locator(".rail > section")).toHaveCSS("width", "260px");
  await expect(inspector).toHaveCSS("width", "360px");
  for (const [width, height] of [
    [1024, 768],
    [1280, 720],
    [1440, 900],
    [1920, 1080],
  ]) {
    await page.setViewportSize({ width, height });
    for (const [grip, max] of [
      [left, Math.min(480, width * 0.25)],
      [right, Math.min(640, width * 0.36)],
    ] as const) {
      await expect(grip).toHaveAttribute("aria-valuemax", String(max));
      await grip.press("End");
      await expect(grip).toHaveAttribute("aria-valuenow", String(max));
    }
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth === innerWidth,
      ),
    ).toBe(true);
  }
  await left.press("Enter");
  await right.press("Enter");
  await palette.click();
  await page.setViewportSize({ width: 1440, height: 900 });
  const ribbon = page
    .getByRole("tablist", { name: "Simulator" })
    .getByRole("tab");
  expect((await ribbon.allTextContents()).slice(1, 4)).toEqual([
    "Setup",
    "Initialization",
    "Simulation",
  ]);
  await ribbon.filter({ hasText: "Initialization" }).click();
  for (const name of ["Method", "Scope"])
    await expect(
      page.getByRole("combobox", { name, exact: true }),
    ).toBeVisible();
  for (const name of [
    "Initialize",
    "Check Conditioning",
    "Solve from Current Point",
    "Continuation Solve…",
  ])
    await expect(button(name)).toBeVisible();
  await setTheme(page, "dark");
  await shot("09-initialization-ribbon-dark");
  await setTheme(page, "light");
  await button("Continuation Solve…").click();
  const dialog = page.getByRole("dialog", { name: "Continuation Solve" });
  await expect(dialog).toBeVisible();
  await shot("10-continuation-dialog-light");
  await dialog.getByText("Cancel").click();
  await expect(dialog).toBeHidden();
  await ribbon.filter({ hasText: "Simulation" }).click();
  await expect(button("Initialize")).toHaveCount(0);
  await page.getByRole("tab", { name: "Results & Reports" }).click();
  const sections = page.getByRole("navigation", { name: "Results sections" });
  await sections.getByText("Equations").click();
  const details = page.locator(".center .inspection details[open]");
  const chip = details.locator(".inspection-links button").first();
  await expect(chip).toBeVisible();
  await setTheme(page, "dark");
  await shot("07-equations-variables-dark");
  const variable = await chip.innerText();
  await chip.click();
  await expect(sections.getByText("Variables")).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(details.locator("summary strong")).toHaveText(variable);
  await expect(details.getByText(/Used in [1-9]\d* equation/)).toBeVisible();
  await setTheme(page, "light");
  await expect(details.getByText("Specify Value")).toBeVisible();
  await page.setViewportSize({ width: 1440, height: 1280 });
  await shot("08-variables-expanded-light");
  const equation = await chip.innerText();
  await chip.click();
  await expect(sections.getByText("Equations")).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(details.locator("summary strong")).toHaveText(equation);
  await assertNoBannedText(page);
  await button("Show All").click();
  await expect(button("Show All")).toHaveCount(0);
  await expect(details.nth(1)).toBeVisible();
});

test("HDA marquee, persistent group drag and recycle layout", async ({
  page,
  studio: { url },
}) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  const node = (id: string) =>
    page.locator(`.react-flow__node[data-id="${id}"]`);
  const feed = node("T_FEED"),
    mixer = node("M101");
  await expect(page.locator("article.unit")).toHaveCount(13);
  await setTheme(page, "dark");
  // The manifest adds six energy nodes in a second layout. During that
  // relayout React Flow includes every unmeasured node in the marquee.
  await expect(page.locator(".energy-stream")).toHaveCount(6);
  // Canvas resize schedules a second fit after 150 ms. Measuring sooner
  // can shift the selection by 20 px during the drag.
  await expect(feed).toBeInViewport({ ratio: 0.999 });
  await expect(node("FUEL")).toBeInViewport({ ratio: 0.999 });
  let previous: Awaited<ReturnType<Locator["boundingBox"]>> = null;
  await expect
    .poll(
      async () => {
        const current = await feed.boundingBox();
        const stable =
          current &&
          previous &&
          current.x === previous.x &&
          current.y === previous.y;
        previous = current;
        return stable;
      },
      { intervals: [200] },
    )
    .toBe(true);
  const a = (await feed.boundingBox())!,
    b = (await mixer.boundingBox())!;
  const inspector = page.locator(".inspector");
  await page.mouse.move(a.x - 12, Math.min(a.y, b.y) - 32);
  await page.mouse.down();
  await page.mouse.move(
    b.x + b.width + 12,
    Math.max(a.y + a.height, b.y + b.height) + 32,
    { steps: 12 },
  );
  // Wait for React Flow to apply the final pointer move before releasing.
  await expect(page.locator(".react-flow__node.selected")).toHaveCount(2);
  await page.mouse.up();
  await expect(inspector.locator("header")).toHaveText(
    "2 Equipment · 1 Stream Selected",
  );
  for (const name of ["Toluene Feed", "Feed Mixer", "Stream 1"])
    await expect(
      inspector.getByRole("button", { name, exact: true }),
    ).toBeVisible();
  await assertNoBannedText(page);
  await page.screenshot({
    path: join(screenshotDir, "04-marquee-multiselect-dark.png"),
  });
  const position = (unit: Locator) =>
    unit.evaluate((el) => {
      const m = new DOMMatrix(getComputedStyle(el).transform);
      return { x: m.e, y: m.f };
    });
  async function saved(action: () => Promise<void>) {
    const [response] = await Promise.all([
      page.waitForResponse(url + "/api/patch"),
      action(),
    ]);
    expect(response.ok()).toBe(true);
    expect(await response.json()).toMatchObject({ ok: true });
  }
  const before = await Promise.all([position(feed), position(mixer)]);
  await saved(() => drag(page, a.x + a.width / 2, a.y + a.height / 2, 30, 55));
  const after = await Promise.all([position(feed), position(mixer)]);
  for (const axis of ["x", "y"] as const) {
    const delta = after[0][axis] - before[0][axis];
    expect(delta).toBeGreaterThan(0);
    expect(after[1][axis] - before[1][axis]).toBeCloseTo(delta, 1);
  }
  await page.reload();
  await expect(page.locator("article.unit")).toHaveCount(13);
  expect(await Promise.all([position(feed), position(mixer)])).toEqual(after);
  await saved(() => page.getByRole("button", { name: "Auto-Layout" }).click());
  await expect.poll(() => position(feed)).not.toEqual(after[0]);
  const unitXs = await page
    .locator(".react-flow__node:has(article.unit)")
    .evaluateAll((nodes) => nodes.map((el) => el.getBoundingClientRect().x));
  expect((await feed.boundingBox())!.x).toBe(Math.min(...unitXs));
  let end = -Infinity;
  for (const id of ["T_FEED", "M101", "H101", "R101", "F101", "S101"]) {
    const box = (await node(id).boundingBox())!;
    expect(box.x).toBeGreaterThan(end);
    end = box.x + box.width;
  }
  for (const [id, source] of [
    ["a07", "C101"],
    ["a10", "C102"],
  ]) {
    const path = page.locator(
      `.react-flow__edge[data-id="${id}"] path[marker-end]`,
    );
    const points = await path.evaluate((el) => {
      const line = el as SVGPathElement;
      return [0, line.getTotalLength()].map(
        (d) => line.getPointAtLength(d).matrixTransform(line.getScreenCTM()!).x,
      );
    });
    const start = (await node(source).boundingBox())!;
    expect(points[0]).toBeCloseTo(start.x + start.width, -1);
    expect(points[1]).toBeCloseTo((await mixer.boundingBox())!.x, -1);
    expect(points[1]).toBeLessThan(points[0]);
  }
  await page.mouse.move(0, 0);
  await setTheme(page, "light");
  await page.screenshot({
    path: join(screenshotDir, "05-autolayout-recycles-light.png"),
  });
  await setTheme(page, "dark");
  await page.screenshot({
    path: join(screenshotDir, "06-autolayout-recycles-dark.png"),
  });
});

base(
  "blank project build, connect, spec, delete and undo",
  async ({ page }) => {
    const project = await mkdtemp(join(tmpdir(), "studio-blank-"));
    await run("idaes-studio", [
      "init",
      "--project",
      project,
      "--template",
      "blank",
    ]);
    const srv = await startStudioServer(project);
    const errors: string[] = [];
    page.on("console", (m) => {
      if (m.type() === "error") errors.push(m.text());
    });
    page.on("pageerror", (e) => errors.push(e.message));

    try {
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.goto(srv.url + "/#token=" + srv.token);

      // Empty project state: Run disabled, StartSurface visible, empty DoF
      await expect(page.locator(".start-surface")).toBeVisible();
      await expect(page.locator(".dof")).toHaveText("Empty flowsheet");
      await expect(
        page.getByRole("button", { name: "Run", exact: true }),
      ).toBeDisabled();
      await assertNoBannedText(page);
      await assertNoRawErrorText(page);

      // Open Palette via StartSurface and verify package prompt disables units
      await page
        .getByRole("button", { name: "Add equipment", exact: true })
        .click();
      await expect(
        page.getByText("Add a property package to place equipment"),
      ).toBeVisible();
      await expect(
        page.locator(".equipment-palette button.catalog-item", {
          hasText: "Feed Stream",
        }),
      ).toBeDisabled();
      await assertNoRawErrorText(page);

      // Add a property package via Compounds & Thermodynamics
      await page
        .locator(".palette-missing")
        .getByRole("button", { name: "Compounds & Thermodynamics" })
        .click();
      await page.getByRole("button", { name: "New property package" }).click();
      const editor = page.locator(".db-editor");
      await editor.getByLabel("Package name").fill("water_pkg");
      await editor.getByRole("searchbox").fill("Water");
      await editor
        .getByRole("row")
        .filter({
          has: page.getByRole("button", { name: /▸ Water$/i }),
        })
        .getByRole("button", { name: "Add", exact: true })
        .click();
      const apply = editor.getByRole("button", { name: "Apply", exact: true });
      await expect(apply).toBeEnabled({ timeout: 30_000 });
      await apply.click();
      await expect(editor).toHaveCount(0, { timeout: 45_000 });
      await expect(page.locator(".engineering-sheet")).toContainText(
        "Water PKG",
      );
      await assertNoBannedText(page);
      await assertNoRawErrorText(page);

      // Return to Flowsheet and place Feed and Heater from Palette
      await page
        .getByRole("tablist", { name: "Workspace" })
        .getByRole("tab", { name: "Flowsheet", exact: true })
        .click();
      const paletteBtn = page.getByRole("button", {
        name: "Palette",
        exact: true,
      });
      if ((await paletteBtn.getAttribute("aria-pressed")) !== "true") {
        await paletteBtn.click();
      }
      const search = page.getByRole("searchbox", { name: "Search catalog" });
      await search.fill("Feed Stream");
      const feedBtn = page.locator(".equipment-palette button.catalog-item", {
        hasText: "Feed Stream",
      });
      await expect(feedBtn).toBeEnabled({ timeout: 15_000 });
      await feedBtn.click();
      await expect(page.locator("article.unit")).toHaveCount(1, {
        timeout: 30_000,
      });
      await assertNoRawErrorText(page);

      await search.fill("Heater / Cooler");
      const heaterBtn = page.locator(".equipment-palette button.catalog-item", {
        hasText: "Heater / Cooler",
      });
      await expect(heaterBtn).toBeEnabled({ timeout: 15_000 });
      await heaterBtn.click();
      await expect(page.locator("article.unit")).toHaveCount(2, {
        timeout: 30_000,
      });
      await assertNoRawErrorText(page);

      // Close palette for unobstructed canvas dragging and wait for layout settle
      await paletteBtn.click();
      const feedNode = page.locator('.react-flow__node[data-id^="Feed"]');
      const heaterNode = page.locator('.react-flow__node[data-id^="Heater"]');
      await expect(feedNode).toBeVisible();
      await expect(heaterNode).toBeVisible();
      await waitForStableNode(feedNode);
      await waitForStableNode(heaterNode);

      // Connect Feed outlet -> Heater inlet
      const outHandle = feedNode
        .locator(".react-flow__handle.source:not(.power-anchor)")
        .first();
      const inHandle = heaterNode
        .locator(".react-flow__handle.target:not(.power-anchor)")
        .first();
      const srcBox = (await outHandle.boundingBox())!;
      const dstBox = (await inHandle.boundingBox())!;
      await drag(
        page,
        srcBox.x + srcBox.width / 2,
        srcBox.y + srcBox.height / 2,
        dstBox.x + dstBox.width / 2 - (srcBox.x + srcBox.width / 2),
        dstBox.y + dstBox.height / 2 - (srcBox.y + srcBox.height / 2),
      );
      await expect(
        page.locator(".react-flow__edge path[marker-end]"),
      ).toHaveCount(1, { timeout: 15_000 });
      await expect(page.locator(".toast.danger")).toHaveCount(0);
      await assertNoRawErrorText(page);

      // Fix a spec on Heater
      await heaterNode.locator("article.unit").click();
      await page
        .getByRole("navigation", { name: "Property Editor" })
        .getByRole("button", { name: "Calculation Parameters", exact: true })
        .click();
      const specSelect = page
        .locator('.specifications select[aria-label$=" specification"]')
        .first();
      await expect(specSelect).toBeVisible();
      const specRow = specSelect.locator(
        "xpath=ancestor::div[contains(@class,'spec-row')]",
      );
      await specSelect.selectOption("Fixed");
      await specRow.getByLabel("Value", { exact: true }).fill("1000");
      const commit = page.getByRole("button", { name: "Commit", exact: true });
      await expect(commit).toBeEnabled({ timeout: 15_000 });
      await commit.click();
      await expect(page.locator(".spec-commit-bar")).toHaveCount(0, {
        timeout: 15_000,
      });
      await expect(page.locator(".toast.danger")).toHaveCount(0);
      await assertNoRawErrorText(page);

      // Delete connected Heater (with its saved spec and arc)
      await heaterNode.locator("article.unit").click();
      await page.keyboard.press("Delete");
      await expect(page.locator("article.unit")).toHaveCount(1, {
        timeout: 30_000,
      });
      await expect(
        page.locator(".react-flow__edge path[marker-end]"),
      ).toHaveCount(0);
      await expect(page.locator(".toast.danger")).toHaveCount(0);
      await assertNoBannedText(page);
      await assertNoRawErrorText(page);

      // Undo deletion and confirm Heater + connection return
      await historyEdit(
        page,
        srv.url,
        "undo",
        page.getByRole("button", { name: "Undo", exact: true }),
      );
      await expect(page.locator("article.unit")).toHaveCount(2, {
        timeout: 30_000,
      });
      await expect(
        page.locator(".react-flow__edge path[marker-end]"),
      ).toHaveCount(1, { timeout: 30_000 });
      await expect(page.locator(".toast.danger")).toHaveCount(0);
      await assertNoBannedText(page);
      await assertNoRawErrorText(page);
      expect(errors).toEqual([]);
    } finally {
      await srv.stop();
      await rm(project, { recursive: true, force: true });
    }
  },
);

base(
  "HDA solve, stale notice, bad spec diagnostics jump-back, fix and re-solve",
  async ({ page }) => {
    const project = await mkdtemp(join(tmpdir(), "studio-hda-diag-"));
    await run("idaes-studio", [
      "init",
      "--project",
      project,
      "--template",
      "hda_membrane",
    ]);
    const srv = await startStudioServer(project);
    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];
    page.on("console", (m) => {
      if (m.type() === "error") consoleErrors.push(m.text());
    });
    page.on("pageerror", (e) => pageErrors.push(e.message));

    try {
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.goto(srv.url + "/#token=" + srv.token);
      const units = page.locator("article.unit");
      await expect(units).toHaveCount(13);

      // Solve HDA
      const runBtn = page.getByRole("button", { name: "Run", exact: true });
      await runBtn.click();
      await expect(page.locator(".status-strip")).toContainText("Converged", {
        timeout: 90_000,
      });
      await expect(runBtn).toBeEnabled();

      // Edit a feed spec value -> stale notice appears
      await units
        .filter({ has: page.getByText("Toluene Feed", { exact: true }) })
        .click();
      await page
        .getByRole("navigation", { name: "Property Editor" })
        .getByRole("button", { name: "Calculation Parameters", exact: true })
        .click();
      const flowSelect = page.getByLabel("Toluene Molar Flow specification", {
        exact: true,
      });
      const flowRow = flowSelect.locator(
        "xpath=ancestor::div[contains(@class,'spec-row')]",
      );
      const flowInput = flowRow.getByLabel("Value", { exact: true });
      const origVal = Number(await flowInput.inputValue());
      await flowInput.fill(String(Number((origVal + 0.01).toPrecision(5))));
      const commit = page.getByRole("button", { name: "Commit", exact: true });
      await expect(commit).toBeEnabled();
      await commit.click();
      await expect(page.locator(".spec-commit-bar")).toHaveCount(0, {
        timeout: 15_000,
      });
      await expect(page.locator(".status-strip")).toContainText(
        "Results out of date: edited since last solve",
      );
      await expect(page.locator("main.canvas")).toHaveAttribute(
        "data-stale",
        "true",
      );

      // Commit a bad spec (unfix Toluene Molar Flow -> DoF +1)
      await flowSelect.selectOption("Calculated");
      await expect(page.getByText("Degrees of Freedom 0 → 1")).toBeVisible();
      await expect(commit).toBeEnabled();
      await commit.click();
      await expect(page.locator(".dof")).toHaveText(
        "Degrees of Freedom: +1 (Underspecified)",
        { timeout: 10_000 },
      );

      // Click Run -> failure toast with Open Diagnostics action
      await runBtn.click();
      const openDiag = page
        .locator(".toast")
        .getByRole("button", { name: "Open Diagnostics", exact: true });
      await expect(openDiag).toBeVisible({ timeout: 30_000 });
      await assertNoBannedText(page);
      await assertNoRawErrorText(page);

      // Open Diagnostics from the failure
      await openDiag.click();
      await expect(page.locator(".diag-panel")).toBeVisible();
      await expect(page.locator(".diag-header")).toContainText(
        "Degrees of Freedom 1",
      );
      await expect(page.locator(".rc-ladder-disclosure")).not.toHaveAttribute(
        "open",
      );

      // Click offending unit -> lands on Flowsheet with Calculation Parameters open
      const offenderChips = page.locator(".diag-chips button.diag-ref");
      await expect(offenderChips.first()).toBeVisible({ timeout: 15_000 });
      const feedChip = offenderChips.filter({ hasText: "Toluene Feed" });
      if ((await feedChip.count()) > 0) {
        await feedChip.first().click();
      } else {
        await offenderChips.first().click();
      }
      await expect(
        page
          .getByRole("tablist", { name: "Workspace" })
          .getByRole("tab", { name: "Flowsheet", exact: true }),
      ).toHaveAttribute("aria-selected", "true");
      await expect(page.locator(".inspector")).toBeVisible();
      await expect(
        page
          .getByRole("navigation", { name: "Property Editor" })
          .getByRole("button", { name: "Calculation Parameters", exact: true }),
      ).toHaveAttribute("aria-pressed", "true");
      await expect(page.locator(".inspector header")).not.toHaveText(
        "Flowsheet",
      );

      // Fix spec on Toluene Feed and re-solve
      await units
        .filter({ has: page.getByText("Toluene Feed", { exact: true }) })
        .click();
      await flowSelect.selectOption("Fixed");
      await expect(page.getByText("Degrees of Freedom 1 → 0")).toBeVisible();
      await expect(commit).toBeEnabled();
      await commit.click();
      await expect(page.locator(".dof")).toHaveText(
        "Degrees of Freedom: 0 (Ready)",
        { timeout: 10_000 },
      );

      await runBtn.click();
      await expect(page.locator(".status-strip")).toContainText("Converged", {
        timeout: 90_000,
      });
      await expect(runBtn).toBeEnabled();

      // Verify stream results with units in Stream Table
      await page
        .getByRole("tablist", { name: "Workspace" })
        .getByRole("tab", { name: "Stream Table", exact: true })
        .click();
      await expect(page.locator(".results-note")).toHaveCount(0);
      const matrix = page.locator(".matrix");
      await expect(matrix).toContainText("°C");
      await expect(matrix).toContainText("bar");
      await expect(matrix).toContainText("kmol/h");
      await assertNoBannedText(page);
      await assertNoRawErrorText(page);
      expect(pageErrors).toEqual([]);
      expect(
        consoleErrors.filter(
          (msg) => !/status of 422\b|Failed to load resource/.test(msg),
        ),
      ).toEqual([]);
    } finally {
      await srv.stop();
      await rm(project, { recursive: true, force: true });
    }
  },
);

base("HDA hook-protected delete refusal", async ({ page }) => {
  const project = await mkdtemp(join(tmpdir(), "studio-hda-hook-"));
  await run("idaes-studio", [
    "init",
    "--project",
    project,
    "--template",
    "hda_membrane",
  ]);
  const srv = await startStudioServer(project);
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (m) => {
    if (m.type() === "error") consoleErrors.push(m.text());
  });
  page.on("pageerror", (e) => pageErrors.push(e.message));

  try {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(srv.url + "/#token=" + srv.token);
    const units = page.locator("article.unit");
    await expect(units).toHaveCount(13);
    const tolBot = units.filter({
      has: page.getByText("Toluene Bottoms", { exact: true }),
    });
    await expect(tolBot).toBeVisible();

    await tolBot.click();
    await page.keyboard.press("Delete");

    const toast = page.locator(".toast.danger");
    await expect(toast).toBeVisible({ timeout: 30_000 });
    await expect(toast).toContainText(
      "Toluene Bottoms is used by this project's own model code, so it can't be removed here",
    );
    await expect(
      toast.getByRole("button", { name: "Open Project Files", exact: true }),
    ).toBeVisible();
    await assertNoBannedText(page);
    await assertNoRawErrorText(page);

    // Unit is preserved
    await expect(units).toHaveCount(13);
    await expect(tolBot).toBeVisible();
    expect(pageErrors).toEqual([]);
    expect(
      consoleErrors.filter(
        (msg) => !/status of 422\b|Failed to load resource/.test(msg),
      ),
    ).toEqual([]);
  } finally {
    await srv.stop();
    await rm(project, { recursive: true, force: true });
  }
});

test("HDA responsive chrome budget and PFD legibility matrix", async ({
  page,
  studio: { url, token },
}) => {
  const cases = [
    { width: 1280, height: 800, chrome: 102, canvasW: 916, canvasH: 646 },
    { width: 1366, height: 768, chrome: 102, canvasW: 1002, canvasH: 614 },
    { width: 1440, height: 900, chrome: 102, canvasW: 1036, canvasH: 746 },
    { width: 1920, height: 1080, chrome: 168, canvasW: 1256, canvasH: 860 },
  ] as const;

  for (const theme of ["light", "dark"] as const) {
    for (const c of cases) {
      await page.setViewportSize({ width: c.width, height: c.height });
      await page.evaluate((t) => {
        localStorage.removeItem("studio.leftRailOpen");
        localStorage.removeItem("studio.ribbonCollapsed");
        localStorage.removeItem("studio.inspectorOpen");
        localStorage.removeItem("studio.dockWidths");
        localStorage.setItem("studio.theme", t);
      }, theme);
      await page.goto("about:blank");
      await page.goto(url + "/#token=" + token);
      await expect(page.locator(".workspace")).toHaveAttribute(
        "data-theme",
        theme,
      );
      await expect(page.locator("article.unit")).toHaveCount(13);
      await expect(page.locator(".energy-stream")).toHaveCount(6);
      await waitForStableNode(
        page.locator('.react-flow__node[data-id="T_FEED"]'),
      );

      const metrics = await page.evaluate(() => {
        const doc = document.documentElement;
        const chromeSelectors = [
          ".command",
          ".menubar",
          ".ribbon",
          ".worktabs",
          ".statusbar",
        ];
        const chromeOverflow = chromeSelectors.filter((sel) => {
          const el = document.querySelector(sel);
          return !el || el.scrollWidth > el.clientWidth;
        });
        const tabs = Array.from(
          document.querySelectorAll('.worktabs nav[role="tablist"] button'),
        ).map((el) => el.getBoundingClientRect());
        const tabTops = tabs.map((r) => Math.round(r.top));
        const tabsSingleRow =
          tabs.length > 0 &&
          Math.max(...tabTops) - Math.min(...tabTops) <= 2 &&
          tabs.every((r) => r.height <= 34);

        const canvasRect = document
          .querySelector("main.canvas")!
          .getBoundingClientRect();
        const viewportEl = document.querySelector(".react-flow__viewport")!;
        const zoom = new DOMMatrix(getComputedStyle(viewportEl).transform).a;

        const nameSizes = Array.from(
          document.querySelectorAll("article.unit .unit-caption header b"),
        ).map((el) => parseFloat(getComputedStyle(el).fontSize) * zoom);
        const minUnitNamePx = Math.min(...nameSizes);

        // Duty labels count too: a caption must never cover its heat duty.
        const captions = Array.from(
          document.querySelectorAll(
            "article.unit .unit-caption, .energy-stream",
          ),
        ).map((el) => ({
          text: el.querySelector("b")?.textContent?.trim() ?? "",
          rect: el.getBoundingClientRect(),
        }));
        const overlaps: string[] = [];
        for (let i = 0; i < captions.length; i++) {
          for (let j = i + 1; j < captions.length; j++) {
            const a = captions[i].rect;
            const b = captions[j].rect;
            const hit =
              a.right > b.left + 0.5 &&
              b.right > a.left + 0.5 &&
              a.bottom > b.top + 0.5 &&
              b.bottom > a.top + 0.5;
            if (hit)
              overlaps.push(`${captions[i].text} <-> ${captions[j].text}`);
          }
        }
        const inspector = document.querySelector(".inspector")!;
        const inspectorRight = inspector.getBoundingClientRect().right;
        const clippedSpecs = Array.from(
          inspector.querySelectorAll(
            ".spec-row :is(strong, input, select, button)",
          ),
        )
          .filter((el) => el.getBoundingClientRect().right > inspectorRight)
          .map((el) => el.getAttribute("aria-label") ?? el.textContent);
        return {
          specRows: inspector.querySelectorAll(".spec-row").length,
          clippedSpecs,
          docOverflowX: doc.scrollWidth > window.innerWidth,
          docOverflowY: doc.scrollHeight > window.innerHeight,
          chromeOverflow,
          tabsSingleRow,
          topChrome: Math.round(canvasRect.top),
          canvasW: Math.round(canvasRect.width),
          canvasH: Math.round(canvasRect.height),
          zoom: Number(zoom.toFixed(3)),
          minUnitNamePx: Number(minUnitNamePx.toFixed(2)),
          overlaps,
        };
      });

      console.log(
        `RESPONSIVE_METRIC ${c.width}x${c.height} ${theme}: ${JSON.stringify(metrics)}`,
      );
      expect(metrics.docOverflowX).toBe(false);
      expect(metrics.docOverflowY).toBe(false);
      expect(metrics.chromeOverflow).toEqual([]);
      expect(metrics.tabsSingleRow).toBe(true);
      expect(Math.abs(metrics.topChrome - c.chrome)).toBeLessThanOrEqual(4);
      expect(Math.abs(metrics.canvasW - c.canvasW)).toBeLessThanOrEqual(4);
      expect(Math.abs(metrics.canvasH - c.canvasH)).toBeLessThanOrEqual(4);
      expect(metrics.minUnitNamePx).toBeGreaterThanOrEqual(11);
      expect(metrics.overlaps).toEqual([]);
      expect(metrics.specRows).toBeGreaterThan(0);
      expect(metrics.clippedSpecs).toEqual([]);
      await assertNoBannedText(page);
    }
  }
});

base(
  "persistence of theme, dock/ribbon preferences and saved model edits across reload and server restart",
  async ({ page }) => {
    const project = await mkdtemp(join(tmpdir(), "studio-persist-"));
    await run("idaes-studio", [
      "init",
      "--project",
      project,
      "--template",
      "hda_membrane",
    ]);
    let srv = await startStudioServer(project);
    const errors: string[] = [];
    page.on("console", (m) => {
      if (m.type() === "error") errors.push(m.text());
    });
    page.on("pageerror", (e) => errors.push(e.message));

    try {
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.goto(srv.url + "/#token=" + srv.token);
      await expect(page.locator("article.unit")).toHaveCount(13);

      // 1. Set dark theme, expand ribbon, open palette, resize docks
      await setTheme(page, "dark");
      await page
        .getByRole("button", { name: "Expand Ribbon", exact: true })
        .click();
      await expect(page.locator(".workspace")).toHaveAttribute(
        "data-ribbon",
        "expanded",
      );
      const palette = page.getByRole("button", {
        name: "Palette",
        exact: true,
      });
      if ((await palette.getAttribute("aria-pressed")) !== "true") {
        await palette.click();
      }
      const left = page.getByRole("separator", { name: "Resize left panel" });
      const right = page.getByRole("separator", { name: "Resize right panel" });
      await expect(left).toBeVisible();
      for (const [grip, dx] of [
        [left, 40],
        [right, -60],
      ] as const) {
        const box = (await grip.boundingBox())!;
        await drag(page, box.x + box.width / 2, box.y + box.height / 2, dx, 0);
      }
      await expect(page.locator(".rail > section")).toHaveCSS("width", "300px");
      await expect(page.locator(".inspector")).toHaveCSS("width", "420px");

      // 2. Make and commit a real model edit (Toluene Molar Flow)
      await page
        .locator("article.unit")
        .filter({ has: page.getByText("Toluene Feed", { exact: true }) })
        .click();
      await page
        .getByRole("navigation", { name: "Property Editor" })
        .getByRole("button", { name: "Calculation Parameters", exact: true })
        .click();
      const flowSelect = page.getByLabel("Toluene Molar Flow specification", {
        exact: true,
      });
      const flowRow = flowSelect.locator(
        "xpath=ancestor::div[contains(@class,'spec-row')]",
      );
      const flowInput = flowRow.getByLabel("Value", { exact: true });
      const beforeVal = Number(await flowInput.inputValue());
      const editedVal = Number((beforeVal + 0.05).toPrecision(5));
      await flowInput.fill(String(editedVal));
      const commit = page.getByRole("button", { name: "Commit", exact: true });
      await expect(commit).toBeEnabled();
      await commit.click();
      await expect(page.locator(".spec-commit-bar")).toHaveCount(0, {
        timeout: 15_000,
      });

      const verifyModelEdit = async () => {
        await expect(page.locator("article.unit")).toHaveCount(13, {
          timeout: 30_000,
        });
        await page
          .locator("article.unit")
          .filter({ has: page.getByText("Toluene Feed", { exact: true }) })
          .click();
        await page
          .getByRole("navigation", { name: "Property Editor" })
          .getByRole("button", { name: "Calculation Parameters", exact: true })
          .click();
        const reloadedVal = Number(
          await page
            .getByLabel("Toluene Molar Flow specification", { exact: true })
            .locator("xpath=ancestor::div[contains(@class,'spec-row')]")
            .getByLabel("Value", { exact: true })
            .inputValue(),
        );
        expect(reloadedVal).toBeCloseTo(editedVal, 4);
      };

      const verifyPersistedUiPrefs = async () => {
        await expect(page.locator(".workspace")).toHaveAttribute(
          "data-theme",
          "dark",
        );
        await expect(page.locator(".workspace")).toHaveAttribute(
          "data-ribbon",
          "expanded",
        );
        await expect(
          page.getByRole("button", { name: "Palette", exact: true }),
        ).toHaveAttribute("aria-pressed", "true");
        await expect(page.locator(".rail > section")).toHaveCSS(
          "width",
          "300px",
        );
        await expect(page.locator(".inspector")).toHaveCSS("width", "420px");
      };

      // 3. Theme, dock/ribbon preferences and saved model edits survive page.reload()
      await page.reload();
      await verifyModelEdit();
      await verifyPersistedUiPrefs();

      // 4. Saved model edits survive a full Studio server stop + restart on the same project directory
      await page.goto("about:blank");
      await srv.stop();
      srv = await startStudioServer(project);
      await page.goto(srv.url + "/#token=" + srv.token);
      await verifyModelEdit();

      expect(errors).toEqual([]);
    } finally {
      await srv.stop();
      await rm(project, { recursive: true, force: true });
    }
  },
);
