import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { mkdir, mkdtemp, readFile, rm } from "node:fs/promises";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import path from "node:path";
import { chromium } from "playwright";

const root = await mkdtemp(path.join(tmpdir(), "settlequarry-browser-"));
const output = process.env.SETTLEQUARRY_BROWSER_OUTPUT || path.resolve("artifacts/browser");
await mkdir(output, { recursive: true });
const executable = path.resolve(".venv/bin/settlequarry");
const args = ["--db", path.join(root, "work.sqlite")];
const env = { ...process.env, SETTLEQUARRY_SESSION_KEY: randomBytes(32).toString("hex") };
const run = (input, overrides = {}) => {
  const result = spawnSync(executable, [...args, ...input], { env: { ...env, ...overrides }, encoding: "utf8" });
  assert.equal(result.status, 0, result.stderr);
  return result.stdout;
};
let server, browser;
try {
  run(["init"]);
  const tokens = {};
  for (const [name, role] of [["alex", "analyst"], ["casey", "checker"]]) {
    const location = path.join(root, name + ".token");
    run(["user", name, role, location]);
    tokens[name] = (await readFile(location, "utf8")).trim();
  }
  const socket = createServer();
  await new Promise((resolve) => socket.listen(0, "127.0.0.1", resolve));
  const port = socket.address().port;
  await new Promise((resolve) => socket.close(resolve));
  const host = `http://127.0.0.1:${port}`;
  server = spawn(executable, [...args, "serve", "--port", String(port)], { env, stdio: "ignore" });
  for (let tries = 0; tries < 50; tries++) {
    try { if ((await fetch(`${host}/login`)).ok) break; }
    catch { if (tries === 49) throw new Error("workbook did not start"); }
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ bypassCSP: true, viewport: { width: 1440, height: 980 } });
  let views = 0;
  const audit = async () => {
    await page.addScriptTag({ path: "node_modules/axe-core/axe.min.js" });
    const violations = await page.evaluate(async () => (await axe.run({
      runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21aa"] },
    })).violations.map((row) => ({ id: row.id, nodes: row.nodes.map((node) => node.target) })));
    assert.deepEqual(violations, []);
    views++;
  };
  const login = async (name) => {
    await page.goto(`${host}/login`);
    await page.getByLabel("User name").fill(name);
    await page.getByLabel("Access token").fill(tokens[name]);
    await page.getByRole("button", { name: "Sign in" }).click();
    await page.getByRole("heading", { name: "Investigation desk" }).waitFor();
  };
  const change = async (name) => {
    await page.getByRole("button", { name: "Sign out" }).click();
    await login(name);
  };
  await login("alex");
  await page.getByRole("link", { name: "Statements", exact: true }).click();
  await page.getByRole("button", { name: "Load sample scope" }).click();
  await page.getByRole("link", { name: /Fee variance/ }).waitFor();
  await audit();
  await page.screenshot({ path: path.join(output, "desk.png"), fullPage: true });
  await page.getByRole("link", { name: /Fee variance/ }).click();
  const caseUrl = page.url();
  await page.getByRole("button", { name: "Assign case" }).click();
  await page.getByText("Assignment saved.", { exact: true }).waitFor();
  await page.getByText("Add evidence note", { exact: true }).click();
  await page.getByLabel("Source row").selectOption("settlement/S-205");
  await page.getByLabel("Evidence note").fill("Compare the source fee on this synthetic settlement.");
  await page.getByRole("button", { name: "Record note" }).click();
  await page.getByLabel("Signed adjustment (minor units)").fill("125");
  await page.getByLabel("Adjustment rationale").fill("The selected evidence shows an extra fee.");
  await page.getByRole("button", { name: "Propose adjustment" }).click();
  await page.getByText("Proposal sent to review.", { exact: true }).waitFor();
  await audit();
  await page.screenshot({ path: path.join(output, "investigation.png"), fullPage: true });
  await change("casey");
  await page.goto(caseUrl);
  await page.getByLabel("Review rationale").fill("Checked the source fee and amount.");
  await page.getByRole("button", { name: "Record decision" }).click();
  await page.getByText("RESOLVED", { exact: true }).waitFor();
  await change("alex");
  await page.goto(caseUrl);
  await page.getByText("Propose reversal", { exact: true }).click();
  await page.getByLabel("Reversal rationale").fill("New evidence requires reopening the discrepancy.");
  await page.getByRole("button", { name: "Submit reversal" }).click();
  await change("casey");
  await page.goto(caseUrl);
  await page.getByLabel("Review rationale").fill("Reviewed the evidence for reversing the entry.");
  await page.getByRole("button", { name: "Record decision" }).click();
  await page.getByText("OPEN", { exact: true }).waitFor();
  const report = await page.request.get(`${host}/report.json`);
  assert.equal((await report.json()).currency.USD.unresolved_net, -125);
  const auditFile = await page.request.get(`${host}/audit.json`);
  assert.equal((await auditFile.json()).events.at(-1).payload.kind, "reversal");
  await change("alex");
  await page.getByRole("link", { name: /Ambiguous/ }).click();
  const pairingUrl = page.url();
  await page.getByRole("button", { name: "Assign case" }).click();
  await page.getByRole("checkbox", { name: /P-210.+S-210/ }).check();
  await page.getByRole("checkbox", { name: /P-211.+S-211/ }).check();
  await page.getByLabel("Pairing rationale").fill("Confirmed both candidate pairs in the independent synthetic report.");
  await page.getByRole("button", { name: "Propose pairing" }).click();
  await change("casey");
  await page.goto(pairingUrl);
  await page.getByLabel("Review rationale").fill("Checked both proposed pairs and their source evidence.");
  await page.getByRole("button", { name: "Record decision" }).click();
  await page.getByText("RESOLVED", { exact: true }).waitFor();
  await page.getByRole("link", { name: "Reconciliation", exact: true }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
  await audit();
  await page.screenshot({ path: path.join(output, "report-mobile.png"), fullPage: true });
  console.log(`Browser assignment, approval and reversal passed with ${views} axe views.`);
} finally {
  if (browser) await browser.close();
  if (server && server.exitCode === null) {
    const done = new Promise((resolve) => server.once("exit", resolve));
    server.kill();
    await done;
  }
  await rm(root, { recursive: true, force: true });
}
