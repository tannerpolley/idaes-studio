import { expect, test } from "@playwright/test";
import { execFile, spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { promisify } from "node:util";

const run = promisify(execFile);
test("create, adjust and undo an ethanol–water package", async ({ page }) => {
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
    const token = (await readFile(tokenFile, "utf8")).trim();
    await page.goto(url + "/#token=" + token);

    await page
      .getByRole("tablist", { name: "Workspace" })
      .getByRole("tab", { name: /Compounds/ })
      .click();
    await page.getByRole("button", { name: "New property package" }).click();
    const editor = page.locator(".db-editor");
    await editor.getByLabel("Package name").fill("ethanol_blend");
    for (const name of ["Ethanol", "Water"]) {
      await editor.getByRole("searchbox").fill(name);
      await editor
        .getByRole("row")
        .filter({
          has: page.getByRole("button", {
            name: new RegExp("▸ " + name + "$", "i"),
          }),
        })
        .getByRole("button", { name: "Add", exact: true })
        .click();
    }
    await editor.getByRole("radio", { name: /NRTL activity model/ }).check();
    await editor.getByLabel(/αᵢⱼ/).fill("0.37");
    await expect(editor.getByText("Edited")).toBeVisible();
    await editor.getByRole("button", { name: "Apply", exact: true }).click();
    await expect(editor).toHaveCount(0, { timeout: 45_000 });
    const sheet = page.locator(".engineering-sheet");
    const blend = sheet
      .getByRole("row")
      .filter({ hasText: "Ethanol Blend" })
      .filter({ hasText: "NRTL activity model" })
      .filter({ has: page.getByRole("button", { name: "Edit", exact: true }) });
    await expect(blend).toHaveCount(1);
    await expect(
      sheet.getByRole("row", {
        name: "Liquid Ethanol Blend NRTL activity model",
        exact: true,
      }),
    ).toBeVisible();
    await expect(
      sheet.getByRole("row", {
        name: "Vapor Ethanol Blend Ideal",
        exact: true,
      }),
    ).toBeVisible();
    await expect(
      sheet
        .getByRole("row")
        .filter({ hasText: "Water" })
        .filter({ hasText: "Ethanol Blend" }),
    ).toHaveCount(1);
    await page.getByRole("button", { name: "Undo", exact: true }).click();
    await expect(sheet).not.toContainText("Ethanol Blend", { timeout: 45_000 });
  } finally {
    server.kill("SIGTERM");
    await stopped;
    await rm(project, { recursive: true, force: true });
  }
});
