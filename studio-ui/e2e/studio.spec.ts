import { expect, test } from "@playwright/test";
import { execFile, spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { promisify } from "node:util";

const run = promisify(execFile);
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

test("HDA flowsheet, live spec flip, convergence and agent activity", async ({
  page,
}) => {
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
    await page.goto(
      url + "/#token=" + (await readFile(tokenFile, "utf8")).trim(),
    );
    const units = page.locator("article.unit");
    await expect(units).toHaveCount(13);
    for (const name of "T_FEED M101 H101 R101 F101 S101 C101 MEM101 C102 FUEL F102 BENZ TOL_BOT".split(
      " ",
    )) {
      await expect(units.getByText(name, { exact: true })).toBeVisible();
    }
    await expect(
      page.locator(".react-flow__edge path[marker-end]"),
    ).toHaveCount(13);
    await expect(page.locator(".dof")).toHaveText("DOF: 0 (Ready)");
    await expect(page.locator(".unit-residual-ring")).toHaveCount(0);
    await expect(page.locator(".workspace")).toHaveAttribute(
      "data-theme",
      "light",
    );
    await expect(page.locator("body")).not.toContainText(
      /fs\.gas|kg\/m\/s|m\.dual|properties\[0/,
    );
    await expect(page.locator(".specifications")).toContainText(
      "Toluene Molar Flow",
    );
    await page.screenshot({ path: "/tmp/studio-bw-main.png" });
    await units
      .filter({ has: page.getByText("T_FEED", { exact: true }) })
      .click();
    await page
      .getByRole("button", { name: "Specifications", exact: true })
      .click();
    await page
      .getByLabel("Toluene Molar Flow specification", { exact: true })
      .selectOption("Calculated");
    await expect(page.getByText("DOF 0 → 1")).toBeVisible();
    const commit = page.getByRole("button", { name: "Commit", exact: true });
    await expect(commit).toBeEnabled();
    const start = performance.now();
    await commit.click();
    await expect(page.locator(".dof")).toHaveText("DOF: +1 (Underspecified)", {
      timeout: 1000,
    });
    const latency = performance.now() - start;
    console.log("Spec flip latency (ms)", latency);
    expect(latency).toBeLessThan(1000);
    await expect(
      units
        .filter({ has: page.getByText("M101", { exact: true }) })
        .locator(".badges .uc"),
    ).toBeVisible();
    await page.screenshot({ path: "/tmp/studio-bw-specflip.png" });
    await page.getByRole("button", { name: "Undo" }).click();
    await expect(page.locator(".dof")).toHaveText("DOF: 0 (Ready)");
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
    await expect(page.locator(".agent")).toHaveText("s9-editor");
    await expect(
      page.locator(".entry strong").filter({ hasText: "s9-editor" }).first(),
    ).toBeVisible();
    expect(errors).toEqual([]);
  } finally {
    server.kill("SIGTERM");
    await stopped;
    await rm(project, { recursive: true, force: true });
  }
});
