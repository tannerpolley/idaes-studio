import { expect, test } from "@playwright/test";
import { execFile, spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { promisify } from "node:util";

const run = promisify(execFile);
test("solve the ePC-SAFT example and check it against the Engine", async ({
  page,
}) => {
  const parent = await mkdtemp(join(tmpdir(), "studio-epcsaft-"));
  const project = join(parent, "project");
  const args = ["--project", project];
  const init = await run("idaes-studio", [
    "init",
    ...args,
    "--template",
    "epcsaft_flash",
  ]).catch((error) => error);
  // Studio refuses the template with the reason why the Engine is unusable.
  if (init.code) await rm(parent, { recursive: true, force: true });
  test.skip(
    init.code && /ePC-SAFT|Engine/.test(init.stderr),
    init.stderr?.trim().split("\n").at(-1),
  );
  if (init.code) throw init;

  const server = spawn(
    "idaes-studio",
    ["serve", ...args, "--port", "0", "--no-open"],
    { stdio: ["ignore", "ignore", "inherit"] },
  );
  const stopped = once(server, "exit");
  try {
    const runtime = join(project, ".idaes-studio");
    const discovery = join(runtime, "server.json");
    await expect
      .poll(() => readFile(discovery, "utf8").catch(() => ""), {
        timeout: 90_000,
      })
      .toBeTruthy();
    const { port } = JSON.parse(await readFile(discovery, "utf8"));
    const token = (await readFile(join(runtime, "token"), "utf8")).trim();
    await page.goto(`http://127.0.0.1:${port}/#token=${token}`);

    const tabs = page.getByRole("tablist", { name: "Workspace" });
    await tabs.getByRole("tab", { name: /Compounds/ }).click();
    const checks = page.locator(".db-check-summary");
    const check = page.getByRole("button", { name: "Check against Engine" });
    await check.click();
    await expect(checks).toHaveText("9 checks · 9 undecided");

    await expect(page.locator(".status-package")).toContainText("ePC-SAFT");

    await page.getByRole("button", { name: "Run", exact: true }).click();
    await expect(page.locator(".status-solve")).toHaveText(
      "Solver: Converged",
      { timeout: 90_000 },
    );
    await check.click();
    await expect(checks).toHaveText("21 checks · 21 agree", {
      timeout: 60_000,
    });

    // The Engine alone gives a vapor fraction of 0.473767 and 22560.59 W.
    await tabs.getByRole("tab", { name: "Stream Table" }).click();
    const row = (text: string) =>
      page.getByRole("row").filter({ hasText: text });
    await expect(row("Vapor Fraction")).toContainText("0.47377");
    await expect(row("Heater")).toContainText("22.561 kW");
  } finally {
    server.kill("SIGTERM");
    await stopped;
    await rm(parent, { recursive: true, force: true });
  }
});
