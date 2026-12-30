/**
 * A file goes through the UI, the real API and the real pipeline, and every page shows it. The API
 * is shared with the other specs: each test has an account and a workspace name of its own and
 * removes the workspace.
 */
import { mkdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { gzipSync } from "node:zlib";
import { expect, type Page, test } from "@playwright/test";
import { newAddress, signInByApi } from "./auth";
import { check, expectAccessible, open, watchConsole } from "./helpers";

const SCREENS = process.env["SCREENS"] === "1";
const SCREENS_DIR = path.resolve(import.meta.dirname, "../../docs/screens");
/** The server reads or builds one file at a time, so either may have to wait for another test. */
const BUILD_MS = 120_000;

interface Listed {
  workspaces: { id: string; name: string; readonly: boolean }[];
}
interface Meta {
  profile: { label: string; data_label: string };
  default_metric: string;
  metrics: { id: string; label: string }[];
  currency: { symbol: string };
}

test.describe.configure({ timeout: 2 * BUILD_MS });

let name = "";
test.beforeEach(async ({ page }) => {
  const info = test.info();
  name = `E2E ${Date.now()}-${info.workerIndex}-${info.repeatEachIndex}`;
  await signInByApi(page.request, newAddress(SCREENS ? "analyst" : "e2e"));
});
// With the cookies of the page: nobody else sees the workspace, so nobody else can delete it.
test.afterEach(async ({ page: { request } }) => {
  const answer = await request.get("/api/v1/workspaces");
  if (!answer.ok()) return;
  const { workspaces } = (await answer.json()) as Listed;
  for (const { id } of workspaces.filter((w) => w.name === name)) {
    await request.delete(`/api/v1/workspaces/${id}`);
  }
});

const plain = (cents: number) =>
  new Intl.NumberFormat("en-US", { minimumFractionDigits: 2 }).format(cents / 100);

/** Four complete months with a semicolon and a decimal comma, and rows that must not pass. */
function ownFile() {
  const lines = ["day;team;zone;units;total"];
  const cents = [0, 0, 0, 0];
  const teams = ["Alpha", "Beta", "Gamma"];
  const zones = ["North", "South"];
  const two = (n: number) => String(n).padStart(2, "0");
  let i = 0;
  for (const [m, days] of [31, 29, 31, 30].entries()) {
    for (let day = 1; day <= days; day++) {
      for (const [t, team] of teams.entries()) {
        i += 1;
        const units = 1 + ((i * 7 + t) % 5);
        const each = 1000 + t * 750 + ((i * 131) % 377) + m * 40;
        const total = units * each;
        cents[m] = (cents[m] ?? 0) + total;
        const value = `${Math.floor(total / 100)},${two(total % 100)}`;
        const zone = zones[(day + t) % 2] ?? "";
        lines.push(`${two(day)}.${two(m + 1)}.2024;${team};${zone};${units};${value}`);
      }
    }
  }
  const bad = [
    ";Alpha;North;2;10,00",
    ";Beta;South;1;12,50",
    "03.04.2024;Beta;South;1;-5,00",
    "04.04.2024;Gamma;North;2;-7,25",
  ];
  lines.push(...bad);
  return { text: `${lines.join("\n")}\n`, cents, passed: i, quarantined: bad.length };
}

const wizard = (page: Page) => page.getByRole("dialog", { name: "Upload dataset" });

async function start(page: Page): Promise<void> {
  await open(page, "/");
  await page.getByRole("button", { name: "Upload dataset" }).click();
  await expect(page.getByRole("heading", { name: "Choose a file" })).toBeFocused();
}

async function screenshot(page: Page, file: string, whole = false): Promise<void> {
  if (!SCREENS) return;
  mkdirSync(SCREENS_DIR, { recursive: true });
  const size = page.viewportSize();
  const height = whole ? await page.evaluate(() => document.documentElement.scrollHeight) : 900;
  await page.setViewportSize({ width: 1440, height });
  await page.waitForTimeout(300);
  await page.screenshot({ path: path.join(SCREENS_DIR, `${file}.png`) });
  if (size) await page.setViewportSize(size);
}

async function build(page: Page): Promise<void> {
  await wizard(page).getByRole("button", { name: "Build workspace" }).click();
  await expect(page.getByRole("heading", { name: "Build & verify" })).toBeFocused();
  await expect(wizard(page).getByRole("button", { name: "Open workspace" })).toBeVisible({
    timeout: BUILD_MS,
  });
}

/** Opens the new workspace and returns its id, which stands in the link from now on. */
async function enter(page: Page): Promise<string> {
  await wizard(page).getByRole("button", { name: "Open workspace" }).click();
  await expect(page).toHaveURL(/profile=ws_[0-9a-f]{12}/);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.getByRole("combobox", { name: "Dataset" })).toHaveText(name);
  return new URL(page.url()).searchParams.get("profile") ?? "";
}

test("months that are not complete are named, and an ended session asks for a sign-in", async ({
  page,
}) => {
  const problems = watchConsole(page);
  // Nothing on 1 January: the month cannot stand against a whole one.
  const [head, ...rows] = ownFile().text.trimEnd().split("\n");
  const kept = rows.filter((row) => !row.startsWith("01.01.2024"));
  const january = kept.filter((row) => /^\d\d\.01\.2024/.test(row)).length;
  await start(page);
  await page.locator("input[type=file]").setInputFiles({
    name: "teams.csv",
    mimeType: "text/csv",
    buffer: Buffer.from([head, ...kept].join("\n")),
  });
  await wizard(page)
    .getByRole("textbox", { name: "Workspace name" })
    .fill(name, { timeout: BUILD_MS });
  await build(page);
  const id = await enter(page);
  const note = page.getByRole("region", { name: "Incomplete months" });
  for (const route of ["/", "/tree", "/quality"]) {
    await open(page, `${route}?profile=${id}`);
    await expect(note).toContainText("One incomplete month is not part of the monthly figures");
    await expect(note).toContainText(
      `Jan 2024: the file has ${january} rows, dated 2 Jan 2024 to 31 Jan 2024`,
    );
    await check(page);
  }
  await page.emulateMedia({ media: "print" });
  await expect(note).toBeVisible();
  await page.emulateMedia({ media: "screen" });
  expect(problems).toEqual([]);

  // The session ends while the workspace is on screen; the clean-up below needs it back.
  const cookies = await page.context().cookies();
  await page.context().clearCookies();
  try {
    await page
      .getByRole("navigation")
      .first()
      .getByRole("link", { name: /^Overview/ })
      .click();
    const refusal = page.getByRole("alert", { name: "Sign in to open this data set" });
    await expect(refusal).toBeVisible();
    await check(page);
    await refusal.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByRole("dialog", { name: "Sign in" })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(refusal.getByRole("button", { name: "Sign in" })).toBeFocused();
    await refusal.getByRole("link", { name: /^Open / }).click();
    await expect(page).not.toHaveURL(/profile=/);
    await expect(page.getByRole("combobox", { name: "Dataset" })).not.toHaveText(name);
    await expect(page.getByRole("alert")).toHaveCount(0);
  } finally {
    await page.context().addCookies(cookies);
  }
});

test("a file becomes a workspace that every page shows, and is deleted again", async ({ page }) => {
  const problems = watchConsole(page);
  // The name stands in the pictures of the documentation.
  if (SCREENS) name = "Team sales";
  const file = ownFile();
  await start(page);
  await check(page);
  await screenshot(page, "10-upload-wizard-1-upload");
  await page.locator("input[type=file]").setInputFiles({
    name: "teams.csv",
    mimeType: "text/csv",
    buffer: Buffer.from(file.text),
  });

  await expect(page.getByRole("heading", { name: "Map the columns" })).toBeFocused({
    timeout: BUILD_MS,
  });
  await expect(wizard(page)).toContainText("separated by semicolon · decimal comma");
  await expect(wizard(page).getByRole("combobox", { name: "Date: day" })).toBeVisible();
  await wizard(page).getByRole("textbox", { name: "Workspace name" }).fill(name);
  await check(page);
  await wizard(page).evaluate((el) => {
    el.scrollTo(0, 0);
  });
  await screenshot(page, "10-upload-wizard-2-map");

  await build(page);
  const count = (label: string) =>
    wizard(page).locator("dl > div").filter({ hasText: label }).locator("dd");
  await expect(count("Rows read")).toHaveText(String(file.passed + file.quarantined));
  await expect(count("Passed").first()).toContainText(String(file.passed));
  await expect(count("Quarantined")).toContainText(String(file.quarantined));
  await check(page);
  await screenshot(page, "10-upload-wizard-3-build");

  const id = await enter(page);
  const at = (route: string) => `${route}${route.includes("?") ? "&" : "?"}profile=${id}`;
  const meta = (await (await page.request.get(at("/api/v1/meta/schema"))).json()) as Meta;
  expect(meta.profile).toMatchObject({ label: name, data_label: "Uploaded data" });

  // To the cent: the last month and the one before it, as the drawer writes them out.
  await open(page, at("/"));
  const label = meta.metrics.find((m) => m.id === meta.default_metric)?.label ?? "";
  for (const [side, cents] of [
    ["P1", file.cents[3]],
    ["P0", file.cents[2]],
  ] as const) {
    await page.getByRole("button", { name: new RegExp(`^${label}, ${side}:`) }).click();
    await expect(page.getByTestId("explain-verdict").locator("p").first()).toHaveText(
      `${plain(cents ?? 0)}\u00a0${meta.currency.symbol}`,
    );
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);
  }
  await check(page);
  await screenshot(page, "10b-workspace-overview", true);

  await open(page, at("/tree"));
  await expect(page.getByTestId("kpi-tree")).toBeVisible();
  await expect(page.getByTestId("residual")).toHaveText(
    `Residual: 0.00\u00a0${meta.currency.symbol}`,
  );
  await check(page);

  await open(page, at("/quality"));
  await expect(page.getByText("no row was lost")).toBeVisible();
  await expect(
    page.getByRole("button", { name: `Quarantined: ${file.quarantined}. Explain this number` }),
  ).toBeVisible();
  await expect(
    page.getByRole("region", { name: "Quarantined rows" }).locator("tbody tr"),
  ).toHaveCount(file.quarantined);
  await check(page);

  await open(page, at("/lineage"));
  await expect(
    page.getByTestId("lineage-graph").locator("[data-testid^=lineage-node-]").first(),
  ).toBeVisible();
  await check(page);

  // Whether demand can be measured depends on the figures; the page works or says why not.
  await open(page, at("/what-if"));
  const refused = page.getByRole("region", { name: "Not available" });
  await expect(page.getByRole("slider").first().or(refused)).toBeVisible();
  if (await refused.isVisible()) {
    await expect(refused.locator("h2 + p")).toHaveText(/\w+ \w+/);
    await expect(refused).not.toContainText("This profile has no data for this page.");
  }
  await check(page);

  await page.getByRole("button", { name: "Delete workspace" }).click();
  const question = page.getByRole("alertdialog");
  await expect(question).toContainText(name);
  await expect(question.getByRole("button", { name: "Cancel" })).toBeFocused();
  await check(page);
  await question.getByRole("button", { name: "Delete workspace" }).click();
  await expect(page).not.toHaveURL(/profile=/);
  const dataset = page.getByRole("combobox", { name: "Dataset" });
  await expect(dataset).not.toHaveText(name);
  await expect(page.getByText(`“${name}” was deleted.`)).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
  await dataset.click();
  await expect(page.getByRole("option", { name })).toHaveCount(0);
  await page.keyboard.press("Escape");
  const { workspaces } = (await (await page.request.get("/api/v1/workspaces")).json()) as Listed;
  expect(workspaces.some((w) => w.id === id)).toBe(false);
  expect(workspaces.filter((w) => w.readonly).length).toBeGreaterThan(0);
  expect(problems).toEqual([]);

  // The old link says that it is gone and leads to the base data set.
  await page.goto(at("/quality"));
  await expect(page.getByRole("alert")).toBeVisible();
  await page.getByRole("link", { name: /^Open / }).click();
  await expect(page.getByText("no row was lost")).toBeVisible();
});

test("the sample file works as it comes", async ({ page }) => {
  const problems = watchConsole(page);
  await start(page);
  const saved = page.waitForEvent("download");
  await page.getByRole("link", { name: "Download sample CSV" }).click();
  const download = await saved;
  expect(download.suggestedFilename()).toBe("sample.csv");
  const buffer = readFileSync(await download.path());
  await page
    .locator("input[type=file]")
    .setInputFiles({ name: "sample.csv", mimeType: "text/csv", buffer });
  await wizard(page).getByRole("textbox", { name: "Workspace name" }).fill(name);
  await expect(wizard(page).getByRole("button", { name: "Build workspace" })).toHaveAttribute(
    "aria-disabled",
    "false",
  );
  await build(page);
  const id = await enter(page);
  await open(page, `/tree?profile=${id}`);
  await expect(page.getByTestId("residual")).toContainText("Residual: 0.00");
  await expectAccessible(page);
  expect(problems).toEqual([]);
});

test("a file that cannot be used is refused with a reason and a way on", async ({ page }) => {
  await start(page);
  const sent: string[] = [];
  page.on("request", (r) => {
    if (r.url().endsWith("/ingest/upload")) sent.push(r.url());
  });
  const input = page.locator("input[type=file]");
  const give = (fileName: string, text: string) =>
    input.setInputFiles({ name: fileName, mimeType: "text/plain", buffer: Buffer.from(text) });
  const reason = wizard(page).getByRole("alert");

  await give("report.xlsx", "x");
  await expect(reason).toContainText("“report.xlsx” cannot be read");
  expect(sent).toEqual([]);
  await check(page);

  // A table inside a cell is for the server to find.
  await give("orders.json", '[{"day": "2024-01-01", "team": {"name": "Alpha"}, "total": 1}]');
  await expect.poll(() => sent.length).toBe(1);
  await expect(reason).toBeVisible({ timeout: BUILD_MS });
  await expect(reason).not.toContainText("report.xlsx");
  await expect(reason).not.toContainText(/[A-Z]:\\|\/data\/|SELECT|Traceback/);
  await check(page);

  await give("teams.csv", ownFile().text);
  await expect(page.getByRole("heading", { name: "Map the columns" })).toBeFocused({
    timeout: BUILD_MS,
  });
  await expect(reason).toHaveCount(0);
});

test("a packed file is read like the text in it, and the limits come from the server", async ({
  page,
}) => {
  const problems = watchConsole(page);
  const limits = (await (await page.request.get("/api/v1/ingest/limits")).json()) as {
    max_rows: number;
    extensions: string[];
  };
  await start(page);
  await expect(wizard(page)).toContainText(
    `${new Intl.NumberFormat("en-US").format(limits.max_rows)} rows`,
  );
  await expect(wizard(page)).toContainText("use .csv.gz or .parquet");
  for (const extension of limits.extensions) await expect(wizard(page)).toContainText(extension);
  const file = ownFile();
  await page.locator("input[type=file]").setInputFiles({
    name: "teams.csv.gz",
    mimeType: "application/gzip",
    buffer: gzipSync(file.text),
  });
  await expect(page.getByRole("heading", { name: "Map the columns" })).toBeFocused({
    timeout: BUILD_MS,
  });
  await expect(wizard(page)).toContainText("separated by semicolon · decimal comma");
  await wizard(page).getByRole("textbox", { name: "Workspace name" }).fill(name);
  await build(page);
  const rows = wizard(page).locator("dl > div").filter({ hasText: "Rows read" }).locator("dd");
  await expect(rows).toHaveText(String(file.passed + file.quarantined));
  await check(page);
  expect(problems).toEqual([]);
});

test("thousands that look like decimals are asked for, never guessed", async ({ page }) => {
  const problems = watchConsole(page);
  await start(page);
  const days = [31, 29].flatMap((n, m) =>
    Array.from({ length: n }, (_, d) => `${String(d + 1).padStart(2, "0")}.0${m + 1}.2024`),
  );
  const rows = days.flatMap((d) => [`${d};Alpha;1.250`, `${d};Beta;2.500`]);
  const text = `day;team;total\n${rows.join("\n")}\n`;
  await page
    .locator("input[type=file]")
    .setInputFiles({ name: "thousands.csv", mimeType: "text/csv", buffer: Buffer.from(text) });
  await wizard(page).getByRole("textbox", { name: "Workspace name" }).fill(name);
  const question = wizard(page).getByRole("combobox", { name: /^Decimal separator: Choose/ });
  await expect(question).toBeVisible();
  await check(page);
  // The button leads to the question instead of building something.
  await wizard(page).getByRole("button", { name: "Build workspace" }).press("Enter");
  await expect(question).toBeFocused();
  await question.click();
  await page.getByRole("option", { name: /^Comma/ }).click();
  await build(page);
  const id = await enter(page);
  await open(page, `/?profile=${id}`);
  // 29 days of February at 1,250 and 2,500: 108,750.
  await expect(page.getByRole("button", { name: /, P1: 108\.8K/ })).toBeVisible();
  await expectAccessible(page);
  expect(problems).toEqual([]);
});
