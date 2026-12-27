/** Where the change sits (ADR-0022, F3). Independent of the tier and of exact figures. */
import { expect, type Page, test } from "@playwright/test";
import { expectAccessible, open, watchConsole } from "./helpers";

const VIEW = "/tree?view=concentration";
const VERDICTS = ["Localized", "Systemic", "No change", "Too few segments"];
const SECOND = "hotel_bookings";

const headline = (page: Page) =>
  page
    .getByRole("heading", { name: "Concentration of the change" })
    .locator("xpath=ancestor::section[1]");
const treemap = (page: Page) =>
  page
    .getByRole("heading", { name: "Treemap of the change" })
    .locator("xpath=ancestor::section[1]");
const crumbs = (page: Page) => page.getByRole("navigation", { name: "Zoom path" });

/** Opens a drop-down of the page and returns its options' texts, leaving it open. */
async function options(page: Page, name: RegExp): Promise<string[]> {
  await page.getByRole("combobox", { name }).click();
  return page.getByRole("option").allInnerTexts();
}

async function pick(page: Page, name: RegExp, option: string | RegExp): Promise<void> {
  await page.getByRole("combobox", { name }).click();
  await page.getByRole("option", { name: option }).first().click();
}

test("the view is reached from the switch, is accessible and silent", async ({ page }) => {
  const problems = watchConsole(page);
  await open(page, "/tree");
  await page.getByRole("radio", { name: "Concentration" }).click();
  await expect(page).toHaveURL(/view=concentration/);
  await expect(headline(page)).toBeVisible();
  await expect(treemap(page)).toBeVisible();
  await expect(page.locator("[aria-busy=true]")).toHaveCount(0);
  await expect(page.getByRole("alert")).toHaveCount(0);

  // A badge with one of the four names, what it means, and the notice of an accounting split.
  await expect(
    headline(page)
      .getByText(new RegExp(`^(${VERDICTS.join("|")})$`))
      .first(),
  ).toBeVisible();
  await expect(page.getByTestId("verdict-meaning")).not.toBeEmpty();
  await expect(page.getByText(/accounting split of the change/)).toBeVisible();
  await expectAccessible(page);
  expect(problems).toEqual([]);

  await page.getByRole("radio", { name: "Two periods" }).click();
  await expect(page).not.toHaveURL(/view=concentration/);
});

test("the scope changes the verdict, the figures and the list of segments", async ({ page }) => {
  await open(page, VIEW);
  const scopes = await options(page, /^Scope/);
  await page.keyboard.press("Escape");
  expect(scopes.length).toBeGreaterThan(1);
  for (const scope of scopes) {
    await pick(page, /^Scope/, scope);
    await expect(page.getByRole("combobox", { name: /^Scope/ })).toContainText(scope);
    await expect(page.getByRole("alert")).toHaveCount(0);
    await expect(
      headline(page)
        .getByText(new RegExp(`^(${VERDICTS.join("|")})$`))
        .first(),
    ).toBeVisible();
    await expect(page.getByRole("heading", { name: "Largest segments" })).toBeVisible();
    await expect(page.getByText(new RegExp(`scope: ${scope.replace(/[()]/g, ".")}`))).toBeVisible();
  }
  await expectAccessible(page);
});

test("the order of the dimensions is in the link, asks the API again and keeps the page whole", async ({
  page,
}) => {
  await open(page, VIEW);
  const orders = await options(page, /^Order of the dimensions/);
  await page.keyboard.press("Escape");
  expect(orders.length).toBeGreaterThan(1);
  const asked: string[][] = [];
  page.on("request", (r) => {
    const url = new URL(r.url());
    if (url.pathname.endsWith("/decomposition/concentration")) {
      asked.push(url.searchParams.getAll("dims"));
    }
  });
  await pick(page, /^Order of the dimensions/, orders[1] ?? "");
  await expect(page).toHaveURL(/conc_dims=/);
  await expect.poll(() => asked.length).toBeGreaterThan(0);
  expect(new Set(asked.at(-1)).size).toBe(asked.at(-1)?.length);
  await expect(page.locator("[aria-busy=true]")).toHaveCount(0);
  await expect(page.getByRole("alert")).toHaveCount(0);
  await expect(treemap(page)).toBeVisible();
  await expectAccessible(page);

  // The link alone reproduces the order; the first one clears the parameter again.
  await page.reload();
  await expect(page.getByRole("combobox", { name: /^Order of the dimensions/ })).toContainText(
    orders[1] ?? "",
  );
  await pick(page, /^Order of the dimensions/, orders[0] ?? "");
  await expect(page).not.toHaveURL(/conc_dims=/);
});

test("zooming into a tile and back works with the pointer and with the keyboard", async ({
  page,
}) => {
  await open(page, VIEW);
  await expect(crumbs(page).getByRole("button", { name: "Zoom out" })).toBeDisabled();
  const here = () => crumbs(page).locator("li").count();
  expect(await here()).toBe(1);

  // By the pointer: a click selects a tile (and zooms when it holds smaller ones).
  const chart = page.getByRole("img", { name: /^Treemap/ });
  const box = await chart.boundingBox();
  if (!box) throw new Error("no treemap");
  await chart.click({ position: { x: box.width * 0.2, y: box.height * 0.5 } });
  await expect(page.getByRole("combobox", { name: /^Tile/ })).not.toContainText("None");
  // The zoom goes through the link: it has arrived when there is nothing deeper to zoom into.
  await expect(page.getByRole("button", { name: "Zoom in" })).toBeDisabled();
  // The first step of the path leads straight back to the total, however deep the zoom went.
  if ((await here()) > 1) await crumbs(page).getByRole("button").nth(1).click();
  await expect(crumbs(page).locator("li")).toHaveCount(1);

  // By the keyboard: choose a tile that has smaller ones, zoom in, then back by the path.
  await page.getByRole("combobox", { name: /^Tile/ }).focus();
  await page.keyboard.press("Enter");
  const choices = page.getByRole("option");
  await choices.filter({ hasText: " › " }).first().click();
  const zoom = page.getByRole("button", { name: "Zoom in" });
  await expect(zoom).toBeEnabled();
  await zoom.focus();
  await page.keyboard.press("Enter");
  await expect.poll(here).toBeGreaterThan(1);
  await expect(crumbs(page).locator("[aria-current=location]")).toBeVisible();
  await expect(page.getByRole("img", { name: /^Treemap/ })).toHaveAttribute(
    "aria-label",
    /Showing .* › /,
  );
  // One step up at a time, each by the keyboard, until the total.
  const out = crumbs(page).getByRole("button", { name: "Zoom out" });
  for (let depth = await here(); depth > 1; depth--) {
    await out.focus();
    await page.keyboard.press("Enter");
    await expect(crumbs(page).locator("li")).toHaveCount(depth - 1);
  }
  await expect(out).toBeDisabled();
  await expect(page.getByRole("alert")).toHaveCount(0);
  await expectAccessible(page);
});

test("a segment from the chart and from the table filters the whole page through the link", async ({
  page,
}) => {
  await open(page, VIEW);

  // From the chart's controls: choose a segment tile and filter by it.
  await page.getByRole("combobox", { name: /^Tile/ }).click();
  await page.getByRole("option").filter({ hasText: " › " }).first().click();
  const filter = treemap(page).getByRole("button", { name: /^Filter by (?!the selected)/ });
  await expect(filter).toBeEnabled();
  await filter.click();
  await expect(page).toHaveURL(/filters=/);
  const first = new URL(page.url()).searchParams.get("filters");
  expect(first).toBeTruthy();
  await expect(page.locator("[aria-busy=true]")).toHaveCount(0);
  await expect(page.getByRole("alert")).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^Reset Filters/ })).toBeEnabled();
  await expect(headline(page)).toBeVisible();

  // From the table of the same hierarchy, after the filters are cleared.
  await page.getByRole("button", { name: /^Reset Filters/ }).click();
  await expect(page).not.toHaveURL(/filters=/);
  await page.getByRole("button", { name: /^Show as table.*Hierarchy of the change/ }).click();
  const table = page.getByRole("region", { name: /^Hierarchy of the change/ });
  await expect(table).toBeVisible();
  const rows = await table.getByRole("row").count();
  expect(rows).toBeGreaterThan(1);
  await table
    .getByRole("button", { name: /^Filter by / })
    .first()
    .click();
  await expect(page).toHaveURL(/filters=/);
  await expect(page.locator("[aria-busy=true]")).toHaveCount(0);
  await expect(page.getByRole("alert")).toHaveCount(0);
  await page.getByRole("button", { name: /^Reset Filters/ }).click();

  // From the list of the largest segments, when the scope has any.
  const largest = page
    .getByRole("heading", { name: "Largest segments" })
    .locator("xpath=ancestor::section[1]");
  if ((await largest.getByRole("button", { name: /^Filter by / }).count()) > 0) {
    await largest
      .getByRole("button", { name: /^Filter by / })
      .first()
      .click();
    await expect(page).toHaveURL(/filters=/);
    await expect(page.getByRole("alert")).toHaveCount(0);
  }
});

test("the Explain drawer opens from a number of the verdict and gives the focus back", async ({
  page,
}) => {
  await open(page, VIEW);
  const number = headline(page).locator("[data-num]").first();
  await number.focus();
  await page.keyboard.press("Enter");
  const drawer = page.getByRole("dialog");
  await expect(drawer).toBeVisible();
  await expect(drawer.getByRole("status", { name: "Loading" })).toHaveCount(0);
  await expect(drawer.getByRole("alert")).toHaveCount(0);
  await expectAccessible(page, "[role=dialog]");
  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();
  await expect(number).toBeFocused();
});

test("the second profile has the view in its own words", async ({ page }) => {
  const answer = await page.request.get(`/api/v1/meta/schema?profile=${SECOND}`);
  test.skip(!answer.ok(), "the second profile has no published data");
  const meta = (await answer.json()) as { segment_by: string[]; metrics: { label: string }[] };
  const problems = watchConsole(page);
  await open(page, `${VIEW}&profile=${SECOND}`);
  await expect(headline(page)).toBeVisible();
  await expect(treemap(page)).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
  const scopes = await options(page, /^Scope/);
  await page.keyboard.press("Escape");
  expect(scopes.length).toBeGreaterThan(1);
  if (meta.segment_by.length > 1) {
    const orders = await options(page, /^Order of the dimensions/);
    await page.keyboard.press("Escape");
    expect(orders).toHaveLength(
      meta.segment_by.length === 2 ? 2 : meta.segment_by.length === 3 ? 6 : orders.length,
    );
  }
  await expectAccessible(page);
  expect(problems).toEqual([]);
});

test("nothing scrolls sideways at 1280 px, with the table open and the view zoomed", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await open(page, VIEW);
  const sideways = () =>
    page.evaluate(
      () => document.documentElement.scrollWidth > document.documentElement.clientWidth,
    );
  expect(await sideways()).toBe(false);
  await page.getByRole("button", { name: /^Show as table.*Hierarchy of the change/ }).click();
  await page.getByRole("button", { name: /^Show as table.*Concentration of the change/ }).click();
  expect(await sideways()).toBe(false);
  await page.getByRole("combobox", { name: /^Tile/ }).click();
  await page.getByRole("option").filter({ hasText: " › " }).first().click();
  await page.getByRole("button", { name: "Zoom in" }).click();
  expect(await sideways()).toBe(false);
  await expect(page.getByRole("alert")).toHaveCount(0);
});
