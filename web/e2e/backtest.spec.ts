import { expect, type Page, test } from "@playwright/test";
import { expectAccessible, open, watchConsole } from "./helpers";

const PATH = "/backtest";
const SECOND_PROFILE = "hotel_bookings";

interface Schema {
  data_span: { last_month: string; months_end: string };
  metrics: { id: string; label: string }[];
}
interface Answer {
  status: "ok" | "insufficient_history";
  message: string | null;
  horizon: { start: string; end: string } | null;
  result: { revenue: { terms: { label: string }[]; months: unknown[] }; profit: unknown } | null;
}

const schemaOf = async (page: Page): Promise<Schema> =>
  (await (await page.request.get("/api/v1/meta/schema")).json()) as Schema;

const answerOf = async (page: Page): Promise<Answer> =>
  (await (await page.request.get("/api/v1/whatif/backtest")).json()) as Answer;

/** A panel has no name of its own: it is the section of its heading. */
const panelOf = (page: Page, title: string) =>
  page.locator("section").filter({ has: page.getByRole("heading", { name: title, exact: true }) });

const tableOf = (page: Page, title: string) => panelOf(page, title).getByRole("table");

test("the page is accessible and shows both outputs, one at a time", async ({ page }) => {
  const problems = watchConsole(page);
  const answer = await answerOf(page);
  test.skip(
    answer.status !== "ok" || !answer.result?.profit,
    "this database has nothing to replay",
  );
  await open(page, PATH);
  await expect(panelOf(page, "Predicted vs Actual")).toBeVisible();
  await expect(panelOf(page, "Error Attribution")).toBeVisible();
  await expect(panelOf(page, "Replayed levers")).toBeVisible();
  await expect(page.getByRole("region", { name: "Question" })).toBeVisible();
  await expectAccessible(page);

  const group = page.getByRole("radiogroup", { name: /^Outcome/ });
  const radios = group.getByRole("radio");
  await expect(radios).toHaveCount(2);
  const second = radios.nth(1);
  const labels = await group.locator("label").allInnerTexts();
  const firstLabel = (labels[0] ?? "").trim();
  const secondLabel = (labels[1] ?? "").trim();
  expect(firstLabel).not.toBe("");
  await expect(page.getByLabel(`Forecast, ${firstLabel}`, { exact: true })).toBeVisible();
  await second.click();
  await expect(page.getByLabel(`Forecast, ${secondLabel}`, { exact: true })).toBeVisible();
  await expect(page.getByLabel(`Forecast, ${firstLabel}`, { exact: true })).toHaveCount(0);
  await expect(panelOf(page, "Predicted vs Actual")).toContainText(secondLabel);
  await expectAccessible(page);
  expect(problems).toEqual([]);
});

test("a measure of the error is never graded", async ({ page }) => {
  const answer = await answerOf(page);
  test.skip(answer.status !== "ok", "this database has nothing to replay");
  await open(page, PATH);
  await expect(page.getByRole("main")).not.toContainText(
    /\b(good|bad|poor|accurate|passes|fails|target)\b/i,
  );
});

test("another horizon goes into the link, the request and the page, and survives a reload", async ({
  page,
}) => {
  const { data_span: span } = await schemaOf(page);
  await open(page, PATH);
  await page.getByRole("combobox", { name: /^First month/ }).click();
  await page.getByRole("option").last().click();
  await page.getByRole("combobox", { name: /^Last month/ }).click();
  await page.getByRole("option").last().click();
  await expect(page.getByText("1 month", { exact: true })).toBeVisible();
  const asked = page.waitForResponse(
    (r) => r.url().includes("/whatif/backtest") && r.url().includes("horizon_from="),
  );
  await page.getByRole("button", { name: "Apply horizon" }).click();
  const response = await asked;
  expect(response.status()).toBe(200);
  const expected = new RegExp(`backtest_from=${span.last_month}.*backtest_to=${span.months_end}`);
  await expect(page).toHaveURL(expected);
  await expect(page.locator("[aria-busy=true]")).toHaveCount(0);
  await expect(page.getByRole("alert")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Default horizon" })).toBeVisible();

  await page.getByRole("button", { name: /^Show as table.*per month/ }).click();
  await expect(tableOf(page, "Predicted vs Actual").getByRole("row")).toHaveCount(2);

  await page.reload();
  await expect(page).toHaveURL(expected);
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.getByRole("status", { name: "Loading" })).toHaveCount(0);
  await expect(page.getByRole("combobox", { name: /^First month/ })).toBeVisible();
  await expect(page.getByRole("button", { name: "Default horizon" })).toBeVisible();

  await page.getByRole("button", { name: "Default horizon" }).click();
  await expect(page).not.toHaveURL(/backtest_from=/);
});

test("a figure of the table explains itself and gives focus back", async ({ page }) => {
  const answer = await answerOf(page);
  test.skip(answer.status !== "ok", "this database has nothing to replay");
  await open(page, PATH);
  await page.getByRole("button", { name: /^Show as table.*terms of the error/ }).click();
  const table = tableOf(page, "Error Attribution");
  const number = table.locator("[data-num]").first();
  await number.focus();
  await page.keyboard.press("Enter");
  const drawer = page.getByTestId("explain-drawer");
  await expect(drawer).toBeVisible();
  await expect(drawer.getByRole("status", { name: "Loading" })).toHaveCount(0);
  await expect(drawer.getByRole("alert")).toHaveCount(0);
  await expectAccessible(page, "[role=dialog]");
  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();
  await expect(number).toBeFocused();
});

test("a bar of the attribution opens the explanation of its number", async ({ page }) => {
  const answer = await answerOf(page);
  test.skip(answer.status !== "ok", "this database has nothing to replay");
  await open(page, PATH);
  const chart = page.getByRole("img", { name: /^Forecast, the terms of the error/ });
  await chart.scrollIntoViewIfNeeded();
  const box = await chart.boundingBox();
  if (!box) throw new Error("the attribution chart has no box");
  // The bars are rows, the first one is the forecast; its level is a bar from the axis.
  await page.mouse.click(box.x + box.width / 2, box.y + 28);
  const drawer = page.getByTestId("explain-drawer");
  await expect(drawer).toBeVisible();
  await expect(drawer.getByRole("alert")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();
});

test("the page does not scroll sideways at 1280 px", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await open(page, PATH);
  await page.getByRole("button", { name: /^Show as table.*per month/ }).click();
  const wider = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(wider).toBeLessThanOrEqual(0);
});

test("a profile without the simulator gets the closed page with its own reason", async ({
  page,
}) => {
  const known = await page.request.get(`/api/v1/meta/schema?profile=${SECOND_PROFILE}`);
  test.skip(!known.ok(), "this database has no second profile");
  const meta = (await known.json()) as {
    profile: { label: string };
    capabilities: { whatif: boolean; whatif_note: string | null };
  };
  test.skip(meta.capabilities.whatif, "the second profile has a simulator");
  const problems = watchConsole(page);
  await page.goto(`${PATH}?profile=${SECOND_PROFILE}`);
  await expect(
    page.getByRole("heading", {
      name: `Scenario Backtest is not available for ${meta.profile.label}`,
    }),
  ).toBeVisible();
  await expect(page.getByRole("main")).toContainText(meta.capabilities.whatif_note ?? "");
  await expect(page.getByRole("region", { name: "Horizon" })).toHaveCount(0);
  await expect(page.getByRole("alert")).toHaveCount(0);
  await expectAccessible(page);
  expect(problems.filter((p) => !p.includes("422"))).toEqual([]);
});

test("a history too short for the replay is a calm state with the message of the API", async ({
  page,
}) => {
  const message = "There are fewer than 4 complete months of data.";
  await page.route("**/api/v1/whatif/backtest*", async (route) => {
    const real = (await (await route.fetch()).json()) as Answer;
    await route.fulfill({
      json: { ...real, status: "insufficient_history", message, result: null, horizon: null },
    });
  });
  await open(page, PATH);
  await expect(page.getByRole("status", { name: "Not enough history" })).toContainText(message);
  await expect(page.getByRole("region", { name: "Horizon" })).toBeVisible();
  await expectAccessible(page);
});
