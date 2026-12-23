import { expect, test, type Page } from "@playwright/test";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

const shots = process.env.STUDIO_SCREENSHOT_DIR || "/tmp";
const BANNED_TEXT =
  /\bMCP\b|\bJSON\b|\bAPI\b|\bschema\b|\bendpoint\b|\bpatch\b|\bop\b|fs\.|_unit\b/;

// y must solve x == y**2, which has no real root once x is negative.
const HOOKS = `import pyomo.environ as pyo
def post_build(m):
    m.fs.x = pyo.Var(initialize=4)
    m.fs.y = pyo.Var(initialize=3)
def custom_constraints(m):
    m.fs.balance = pyo.Constraint(expr=m.fs.x == m.fs.y**2)
`;
// Run needs at least one unit; this one is inert.
const FLOWSHEET = `name: outcome
units:
  H:
    type_id: idaes.core:UnitModelBlock
specs:
  - target: x
    value: 4
`;

async function startStudioServer(project: string) {
  const runtime = join(project, ".idaes-studio");
  const server = spawn(
    "idaes-studio",
    ["serve", "--project", project, "--port", "0", "--no-open"],
    { stdio: ["ignore", "ignore", "inherit"] },
  );
  const stopped = once(server, "exit");
  const stop = async () => {
    if (server.exitCode === null) server.kill("SIGTERM");
    await stopped;
  };
  try {
    const discovery = () => {
      if (server.exitCode !== null)
        throw new Error(`idaes-studio serve exited early (${server.exitCode})`);
      return readFile(join(runtime, "server.json"), "utf8").catch(() => "");
    };
    await expect.poll(discovery, { timeout: 90_000 }).toBeTruthy();
    const { port } = JSON.parse(await discovery()) as { port: number };
    const token = (await readFile(join(runtime, "token"), "utf8")).trim();
    return { url: `http://127.0.0.1:${port}`, token, stop };
  } catch (err) {
    await stop();
    throw err;
  }
}

test("a solve outcome survives a page reload and goes stale after an edit", async ({
  page,
}) => {
  const project = await mkdtemp(join(tmpdir(), "studio-outcome-"));
  await writeFile(join(project, "hooks.py"), HOOKS);
  await writeFile(join(project, "flowsheet.yaml"), FLOWSHEET);
  await mkdir(shots, { recursive: true });
  const srv = await startStudioServer(project);
  const strip = page.locator(".status-strip");
  const summary = page.locator(".conv-summary");
  const shot = async (name: string) => {
    await expect(page.locator("article.unit")).toBeInViewport({ ratio: 1 });
    await expect(page.locator("body")).not.toContainText(BANNED_TEXT);
    await page.screenshot({ path: join(shots, `outcome-${name}.png`) });
  };
  const setX = async (value: number) => {
    const headers = { Authorization: "Bearer " + srv.token };
    const { rev } = await (
      await page.request.get(srv.url + "/api/status", { headers })
    ).json();
    const reply = await page.request.post(srv.url + "/api/patch", {
      headers,
      data: { expected_rev: rev, ops: [{ op: "set_spec", target: "x", value }] },
    });
    expect((await reply.json()).ok).toBe(true);
  };
  const solve = (page: Page) =>
    page.getByRole("button", { name: "Run", exact: true }).click();
  try {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(srv.url + "/#token=" + srv.token);
    await solve(page);
    const converged =
      /Converged · \d+ iterations? · primal infeasibility \S+ · [\d.]+ s/;
    await expect(strip).toHaveText(converged, { timeout: 60_000 });
    await expect(summary).toContainText(converged);
    await shot("converged");

    await setX(-4);
    await expect(strip).toContainText("Results out of date");
    await solve(page);
    const headline = "Did not converge: values shown are not a solution";
    await expect(strip).toHaveText(headline, { timeout: 60_000 });
    await expect(summary).toContainText("The final iterate was not loaded.");
    await shot("failed");

    const openSolver = () =>
      page.getByRole("button", { name: "Solver", exact: true }).click();
    await page.reload();
    await expect(strip).toHaveText(headline);
    await openSolver();
    await expect(summary).toContainText(/Infeasible · \d+ iterations?/);
    await expect(summary).toContainText("The final iterate was not loaded.");
    await shot("failed-reloaded");

    await setX(9);
    const stale = "Results out of date: edited since last solve";
    await expect(strip).toHaveText(stale);
    await page.reload();
    await expect(strip).toHaveText(stale);
    await openSolver();
    await expect(summary).toContainText("Results out of date");
    await shot("stale");

    // Runs the toolbar does not offer, as another client would start them.
    const solveWith = async (data: object) => {
      const headers = { Authorization: "Bearer " + srv.token };
      const reply = await page.request.post(srv.url + "/api/solve", {
        headers,
        data,
      });
      expect(reply.ok()).toBe(true);
    };
    await setX(-4);
    await solveWith({
      pipeline: "guided",
      options: { studio_recovery: { stages: ["solve"] } },
    });
    await expect(strip).toHaveText(
      "Did not converge: values shown are from before the run",
    );
    await expect(summary).toContainText("saved for diagnosis, not loaded.");
    await shot("guided-failed");
    await solveWith({ pipeline: "direct", timeout_s: 0.001 });
    await expect(strip).toHaveText("Timed out: earlier values were restored");
    await shot("timeout");

    // A stopped run restores values that may already be out of date.
    const reloaded = async (state: string, text: string | RegExp) => {
      for (const [theme, width] of [
        ["light", 1440],
        ["dark", 900],
      ] as const) {
        const view = (name: string) =>
          page.screenshot({
            path: join(shots, `outcome-${state}-${name}-${theme}-${width}.png`),
          });
        await page.setViewportSize({ width, height: 900 });
        await page.evaluate((t) => localStorage.setItem("studio.theme", t), theme);
        await page.reload();
        await expect(page.locator(".workspace")).toHaveAttribute(
          "data-theme",
          theme,
        );
        await expect(strip).toHaveText(text);
        await openSolver();
        await expect(summary).toContainText("Timed out");
        await expect(summary.getByText("Results out of date")).toHaveCount(
          text === stale ? 1 : 0,
        );
        await expect(page.locator("article.unit")).toBeInViewport();
        await view("solver");
        for (const [tab, section] of [
          ["Stream Table", null],
          ["Results & Reports", "Summary Report"],
        ] as const) {
          await page.getByRole("tab", { name: tab, exact: true }).click();
          if (section)
            await page
              .getByRole("navigation", { name: "Results sections" })
              .getByRole("button", { name: section, exact: true })
              .click();
          await expect(page.locator(".results-note")).toHaveText(
            text === stale ? [stale] : [],
          );
          await view(section ? "summary" : "streams");
        }
      }
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.reload();
    };
    const timeOut = () => solveWith({ pipeline: "direct", timeout_s: 0.001 });
    await setX(9);
    await solve(page);
    await expect(strip).toHaveText(converged, { timeout: 60_000 });
    await timeOut();
    await expect(strip).toHaveText("Timed out: earlier values were restored");
    await reloaded("unchanged", "Timed out: earlier values were restored");
    await setX(16);
    await expect(strip).toHaveText(stale);
    await timeOut();
    await expect(strip).toHaveText(stale);
    await reloaded("outdated", stale);

    await solve(page);
    await expect(strip).toHaveText(converged, { timeout: 60_000 });
    await page.reload();
    await expect(strip).toHaveText(/Converged · \d+ iterations?/);
    await expect(page.locator("body")).not.toContainText("out of date");
  } finally {
    await srv.stop();
    await rm(project, { recursive: true, force: true });
  }
});
