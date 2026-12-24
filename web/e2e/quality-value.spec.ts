import { expect, type Page, test } from "@playwright/test";
import { expectAccessible, open, watchConsole } from "./helpers";

const TITLE = "Value carried by rejected rows";
const SECOND_PROFILE = "hotel_bookings";

interface Counted {
  value: number;
  explain_key: string;
}
interface Counts {
  value: Counted | null;
}
interface Summary {
  materiality: { note: string; total: Counts; rules: { rule_code: string }[] } | null;
}

const summaryOf = async (page: Page, profile?: string): Promise<Summary> =>
  (await (
    await page.request.get(`/api/v1/quality/summary${profile ? `?profile=${profile}` : ""}`)
  ).json()) as Summary;

const panelOf = (page: Page) =>
  page.locator("section").filter({ has: page.getByRole("heading", { name: TITLE }) });

const grouped = (value: number) =>
  value.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

test("the panel shows what the rejected rows carry, and says so when there are none", async ({
  page,
}) => {
  const { materiality } = await summaryOf(page);
  test.skip(!materiality, "the profile has no value to read");
  const problems = watchConsole(page);
  await open(page, "/quality");
  const panel = panelOf(page);
  await expect(panel).toBeVisible();
  await expect(panel).toContainText(materiality?.note ?? "");

  if (materiality?.rules.length === 0) {
    await expect(panel.getByText("Nothing was rejected in this selection.")).toBeVisible();
    await expect(panel.getByRole("table")).toHaveCount(0);
  } else {
    const table = panel.getByRole("table", { name: `${TITLE}, by rule` });
    await expect(table.getByRole("row")).toHaveCount((materiality?.rules.length ?? 0) + 1);
    await expect(table.getByRole("columnheader", { name: /Share of the value/ })).toBeVisible();
    await expect(table.getByRole("button", { name: /^Inspect / }).first()).toBeVisible();
  }
  // The note itself says "It is not lost revenue"; any other claim of a loss is wrong.
  await expect(panel).not.toContainText(/(?<!not )\b(lost|loss|missed)\b/i);
  expect(problems).toEqual([]);
});

test("the total explains itself with the figure that is on the screen", async ({ page }) => {
  const { materiality } = await summaryOf(page);
  const total = materiality?.total.value;
  test.skip(!total, "nothing was rejected, or no row could be valued");
  await open(page, "/quality");
  await panelOf(page)
    .getByRole("button", { name: /^Value in rejected rows: / })
    .click();
  const drawer = page.getByTestId("explain-drawer");
  await expect(drawer).toBeVisible();
  await expect(drawer).toContainText(grouped(total?.value ?? 0));
  await expectAccessible(page, "[role=dialog]");
});

test("inspecting a rule puts it into the link and the quarantine", async ({ page }) => {
  const { materiality } = await summaryOf(page);
  const code = materiality?.rules[0]?.rule_code;
  test.skip(!code, "nothing was rejected");
  await open(page, "/quality");
  await panelOf(page)
    .getByRole("button", { name: `Inspect ${code ?? ""}` })
    .click();
  await expect(page).toHaveURL(new RegExp(`rule_code=${code ?? ""}`));
  await expect(page.locator("#quarantine")).toBeInViewport();
});

test("the table downloads as a workbook", async ({ page }) => {
  const { materiality } = await summaryOf(page);
  test.skip(!materiality?.rules.length, "nothing was rejected");
  await open(page, "/quality");
  const [file] = await Promise.all([
    page.waitForEvent("download"),
    panelOf(page)
      .getByRole("button", { name: /Export Excel/ })
      .click(),
  ]);
  expect(file.suggestedFilename()).toMatch(/^[a-z0-9-]+_[a-z0-9-]+_\d{4}-\d\d-\d\d\.xlsx$/);
});

test("the panel is accessible", async ({ page }) => {
  const { materiality } = await summaryOf(page);
  test.skip(!materiality, "the profile has no value to read");
  await open(page, "/quality");
  await expect(panelOf(page)).toBeVisible();
  await expectAccessible(page);
});

test("the second profile has the panel too, or none when it has no value to read", async ({
  page,
}) => {
  const schema = await page.request.get(`/api/v1/meta/schema?profile=${SECOND_PROFILE}`);
  test.skip(!schema.ok(), "the second profile has no published data");
  const { materiality } = await summaryOf(page, SECOND_PROFILE);
  await open(page, `/quality?profile=${SECOND_PROFILE}`);
  if (!materiality) {
    await expect(page.getByRole("heading", { name: TITLE })).toHaveCount(0);
  } else {
    const panel = panelOf(page);
    await expect(panel).toBeVisible();
    await expect(panel).toContainText(materiality.note);
    await expect(panel).not.toContainText(/\b(rental|rented|car|cars|vehicles?|fleet)\b|₴|UAH/i);
  }
  await expectAccessible(page);
});
