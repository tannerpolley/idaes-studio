import { expect, test, type Locator, type Page } from "@playwright/test";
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

test("HDA flowsheet, live spec flip, convergence and agent activity", async ({
  page,
}) => {
  await mkdir(screenshotDir, { recursive: true });
  const project = await mkdtemp(join(tmpdir(), "studio-hda-"));
  const runtime = join(project, ".idaes-studio");
  const args = ["--project", project];
  await run("idaes-studio", ["init", ...args, "--template", "hda_membrane"]);
  const server = spawn(
    "idaes-studio",
    ["serve", ...args, "--port", "0", "--no-open"],
    { stdio: ["ignore", "ignore", "inherit"] },
  );
  const stopped = once(server, "exit");
  try {
    const discovery = join(runtime, "server.json");
    await expect
      .poll(() => readFile(discovery, "utf8").catch(() => ""), {
        timeout: 90_000,
      })
      .toBeTruthy();
    const { port } = JSON.parse(await readFile(discovery, "utf8"));
    const tokenFile = join(runtime, "token");
    const url = "http://127.0.0.1:" + port;
    const errors: string[] = [];
    page.on("console", (m) => {
      if (m.type() === "error") errors.push(m.text());
    });
    page.on("pageerror", (e) => errors.push(e.message));
    const token = (await readFile(tokenFile, "utf8")).trim();
    await page.goto(url + "/#token=" + token);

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
    await expect(
      page.locator(".react-flow__edge path[marker-end]"),
    ).toHaveCount(13);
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
              document.querySelector(".inspector")!.getBoundingClientRect()
                .left,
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
    ).toHaveCount(6);
    const centerTabs = page
      .getByRole("tablist", { name: "Workspace" })
      .getByRole("tab");
    await expect(centerTabs).toHaveCount(5);

    const unitSelect = page.locator(
      '.statusbar select[aria-label="Unit System"]',
    );
    await expect(unitSelect).toHaveValue("Metric");
    await expect(unitSelect.locator("option:checked")).toHaveText(
      "Metric (bar, °C)",
    );

    // Compounds & Thermodynamics
    await centerTabs
      .filter({ hasText: "Compounds & Thermodynamics" })
      .click();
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
    await expect(
      page.locator(".react-flow__edge path[marker-end]"),
    ).toHaveCount(13);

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

    await aiDrawer
      .getByLabel("Cooler heat duty", { exact: true })
      .fill("-100");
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
            const chromeOk = [".menubar", ".command", ".ribbon", ".statusbar"].every(
              (sel) => {
                const el = document.querySelector(sel);
                return el ? el.scrollWidth <= el.clientWidth : false;
              },
            );
            return (
              doc.scrollWidth <= window.innerWidth &&
              doc.scrollHeight <= window.innerHeight &&
              chromeOk
            );
          }),
        )
        .toBe(true);
      await assertNoBannedText(page);
      await expect(page.getByRole("button", { name: "Auto-Layout" })).toBeVisible();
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
      await expect(page.locator(".status-solve")).toHaveText(
        "Solver: Converged",
      );
    await assertNoBannedText(page);
    expect(errors).toEqual([]);
  } finally {
    server.kill("SIGTERM");
    await stopped;
    await rm(project, { recursive: true, force: true });
  }
});
