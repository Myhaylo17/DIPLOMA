import ExcelJS from "exceljs";
import { expect, type Page, test, type TestInfo } from "@playwright/test";
import { expectAccessible, offerScenarios, open, watchConsole } from "./helpers";

const NAME = "Download Executive Report";
const SHEETS = ["Summary & Provenance", "KPIs", "Change Drivers", "Decomposition"];
const SECOND_PROFILE = "hotel_bookings";

interface Meta {
  profile: { label: string; data_label: string };
  capabilities: { whatif: boolean };
  whatif: { levers: { id: string; by: string | null; max: number }[] } | null;
  dimensions: { id: string; values: string[] }[];
}

/** Presses the button and reads the workbook that comes back, as Excel would. */
async function download(page: Page, info: TestInfo, name: string) {
  const [file] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: NAME }).click(),
  ]);
  const target = info.outputPath(name);
  await file.saveAs(target);
  const book = new ExcelJS.Workbook();
  await book.xlsx.readFile(target);
  return { book, fileName: file.suggestedFilename() };
}

/** Text cells are strings; anything else reads as empty. */
const text = (value: ExcelJS.CellValue | undefined) => (typeof value === "string" ? value : "");

/** The `[label, value]` lines under the title of a sheet. */
function facts(sheet: ExcelJS.Worksheet): Record<string, string> {
  const view = sheet.views[0];
  const header = view?.state === "frozen" ? (view.ySplit ?? 0) : 0;
  const out: Record<string, string> = {};
  for (let r = 2; r < header - 1; r++) {
    out[text(sheet.getCell(r, 1).value)] = text(sheet.getCell(r, 2).value);
  }
  return out;
}

/** Rows below the header of the first table. */
function rows(sheet: ExcelJS.Worksheet): ExcelJS.CellValue[][] {
  const view = sheet.views[0];
  const header = view?.state === "frozen" ? (view.ySplit ?? 0) : 0;
  const out: ExcelJS.CellValue[][] = [];
  for (let r = header + 1; r <= sheet.rowCount; r++) {
    const row = sheet.getRow(r);
    if (row.getCell(1).value === null) break;
    out.push((row.values as ExcelJS.CellValue[]).slice(1));
  }
  return out;
}

const sheetOf = (book: ExcelJS.Workbook, name: string) => {
  const sheet = book.getWorksheet(name);
  if (!sheet) throw new Error(`no sheet ${name}`);
  return sheet;
};

async function hasData(page: Page): Promise<boolean> {
  return (await page.getByText("No data in this selection").count()) === 0;
}

test("the overview downloads a workbook of the current selection", async ({ page }, info) => {
  await open(page, "/");
  test.skip(!(await hasData(page)), "this tier has nothing in the default selection");
  const problems = watchConsole(page);
  const health = (await (await page.request.get("/api/v1/health")).json()) as {
    data_version: string;
    data_label: string;
    data: Record<string, string>;
  };
  const meta = (await (await page.request.get("/api/v1/meta/schema")).json()) as Meta;

  const { book, fileName } = await download(page, info, "overview.xlsx");
  expect(fileName).toMatch(/^overview_executive-report_\d{4}-\d\d-\d\d\.xlsx$/);
  const names = book.worksheets.map((s) => s.name);
  expect(names).toEqual(meta.capabilities.whatif ? [...SHEETS, "Scenarios"] : SHEETS);

  const summary = facts(sheetOf(book, "Summary & Provenance"));
  expect(summary["Data"]).toBe(health.data_label);
  expect(summary["Data version"]).toBe(health.data_version);
  expect(summary["Run"]).toBe(health.data["run_id"]);
  expect(summary["Period"]).toMatch(/^P0 .+ → P1 /);
  expect(summary["Exported"]).toBeTruthy();
  const lines = rows(sheetOf(book, "Summary & Provenance"));
  expect(lines[0]?.[0]).toBe("Headline");
  expect(text(lines[0]?.[1])).toMatch(/(rose by|fell by|did not change)/);

  const kpis = rows(sheetOf(book, "KPIs"));
  expect(kpis.length).toBeGreaterThan(0);
  for (const row of kpis) {
    // A number is a number, never text such as "1,234 ₴".
    for (const value of row.slice(2, 5)) expect(["number", "object"]).toContain(typeof value);
  }
  expect(facts(sheetOf(book, "Change Drivers"))["Reading"]).toContain("not a proof of cause");
  expect(problems).toEqual([]);
});

test("the scenario comparison downloads the same report with its scenarios", async ({
  page,
}, info) => {
  await offerScenarios(page);
  // What the page was given: the saved scenarios of this database, or the offered ones.
  const answer = page.waitForResponse(/\/whatif\/scenarios(\?|$)/);
  await open(page, "/scenarios");
  const { scenarios } = (await (await answer).json()) as { scenarios: { name: string }[] };
  expect(scenarios.length).toBeGreaterThan(1);
  const { book, fileName } = await download(page, info, "scenarios.xlsx");
  expect(fileName).toMatch(/^scenario-comparison_executive-report_\d{4}-\d\d-\d\d\.xlsx$/);
  const sheet = sheetOf(book, "Scenarios");
  const names = new Set(rows(sheet).map((r) => text(r[0])));
  // The page picks the three newest; the list is oldest first.
  expect([...names].sort()).toEqual(
    scenarios
      .slice(-3)
      .map((s) => s.name)
      .sort(),
  );
  for (const row of rows(sheet)) {
    // Scenario, outcome, levers, filters, elasticity, then the figures.
    for (const value of row.slice(5, 9)) expect(typeof value).toBe("number");
    // Without a spread between P5 and P95 there is no probability to state.
    const [low, high, chance] = row.slice(7, 10).map(Number);
    const spread = Math.abs((high ?? 0) - (low ?? 0)) > 1;
    expect(Number.isFinite(chance)).toBe(spread);
  }
});

test("the pages with the button are accessible", async ({ page }) => {
  await offerScenarios(page);
  for (const path of ["/", "/scenarios"]) {
    await open(page, path);
    await expect(page.getByRole("button", { name: NAME })).toBeVisible();
    await expectAccessible(page);
  }
});

test("the second profile has no What-If sheet and says so", async ({ page }, info) => {
  const answer = await page.request.get(`/api/v1/meta/schema?profile=${SECOND_PROFILE}`);
  test.skip(!answer.ok(), "the second profile has no published data");
  await open(page, `/?profile=${SECOND_PROFILE}`);
  const { book } = await download(page, info, "second.xlsx");
  const names = book.worksheets.map((s) => s.name);
  expect(names).toEqual(SHEETS);
  const left = rows(sheetOf(book, "Summary & Provenance")).find((r) => r[0] === "Left out");
  expect(text(left?.[1])).toContain("Scenarios");
  expect(facts(sheetOf(book, "Summary & Provenance"))["Profile"]).toBeTruthy();
});

test("a scenario of older data is run again without writing to the database", async ({ page }) => {
  const meta = (await (await page.request.get("/api/v1/meta/schema")).json()) as Meta;
  const lever = meta.whatif?.levers[0];
  test.skip(!lever, "the profile has no What-If");
  if (!lever) return;
  const key = meta.dimensions.find((d) => d.id === lever.by)?.values[0] ?? "*";
  const body = { levers: { [lever.id]: { [key]: lever.max / 4 } }, use_elasticity: true };
  const result = (await (
    await page.request.post("/api/v1/whatif/simulate", { data: body })
  ).json()) as {
    data_version: string;
  };
  const made = (id: string, name: string, stale: boolean) => ({
    ...body,
    id,
    name,
    profile: "any",
    created_at: "2026-01-01T00:00:00Z",
    data_version: stale ? "0000000000000000" : result.data_version,
    stale,
    filters: {},
    result,
  });
  const list = [made("old", "Old plan", true), made("fresh", "Fresh plan", false)];
  const posted: unknown[] = [];
  await page.route("**/api/v1/whatif/scenarios*", async (route) => {
    const request = route.request();
    if (request.method() !== "POST") return route.fulfill({ json: { scenarios: list } });
    const sent = request.postDataJSON() as { name: string };
    posted.push(sent);
    const next = made("again", sent.name, false);
    list.push(next);
    return route.fulfill({ status: 201, json: next });
  });

  await open(page, "/scenarios?compare=old,fresh");
  const card = page.getByRole("region", { name: /^Scenario A: Old plan/ });
  await expect(page.getByRole("button", { name: "Run again on current data" })).toHaveCount(1);
  await card.getByRole("button", { name: "Run again on current data" }).click();

  await expect(
    page.getByText(/Old plan was run again on current data and saved as Old plan \(run 2\)/),
  ).toBeVisible();
  expect(posted).toEqual([{ ...body, name: "Old plan (run 2)", filters: {} }]);
  await expect(page).toHaveURL(/compare=again(%2C|,)fresh/);
  await expect(page.getByRole("region", { name: /^Scenario A: Old plan \(run 2\)/ })).toBeVisible();
  await expect(page.getByRole("button", { name: "Run again on current data" })).toHaveCount(0);
});
