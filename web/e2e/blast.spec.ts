import { expect, type Page, test } from "@playwright/test";
import { expectAccessible, open, watchConsole } from "./helpers";

/** What the spec needs of the answers; it never looks at a figure, a rule code or a node name. */
interface Num {
  value: number;
}
interface Rule {
  code: string;
  rows: Num;
  phantom: Num | null;
}
interface Blast {
  measure: string | null;
  rules: Rule[];
  blast: { metrics: { id: string; effect: string }[] } | null;
}

const SECOND = "hotel_bookings";

async function ask(page: Page, query: string): Promise<Blast> {
  const answer = await page.request.get(`/api/v1/lineage/blast-radius?${query}`);
  expect(answer.ok()).toBe(true);
  return (await answer.json()) as Blast;
}

/** The rule that holds back the most rows: it has something to show on any tier. */
function richest(rules: Rule[]): Rule {
  const [first, ...rest] = rules;
  if (!first) throw new Error("the profile has no error rule");
  return rest.reduce((best, r) => (r.rows.value > best.rows.value ? r : best), first);
}

const checkbox = (page: Page, code: string) =>
  page.getByRole("checkbox", { name: new RegExp(`^${code}\\b`) });

async function switchOn(page: Page, code: string): Promise<void> {
  const box = checkbox(page, code);
  await box.focus();
  await page.keyboard.press("Space");
  await expect(box).toBeChecked();
  await expect(page.getByTestId("blast-summary")).toBeVisible();
  await expect(page.getByRole("status", { name: "Loading" })).toHaveCount(0);
}

const noSidewaysScroll = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);

test("the page lists the error rules and is accessible before any is chosen", async ({ page }) => {
  const problems = watchConsole(page);
  const { rules } = await ask(page, "");
  await open(page, "/lineage");
  await expect(page.getByRole("heading", { name: "Simulate DQ Rule Failure" })).toBeVisible();
  await expect(page.getByRole("checkbox")).toHaveCount(rules.length);
  for (const { code } of rules) await expect(checkbox(page, code)).not.toBeChecked();
  await expect(page.getByTestId("blast-summary")).toHaveCount(0);
  await expectAccessible(page);
  expect(problems).toEqual([]);
});

test("a rule switched on from the keyboard shows what would pass, in the link and on the graph", async ({
  page,
}) => {
  const problems = watchConsole(page);
  const { rules, measure } = await ask(page, "");
  const rule = richest(rules);
  const selection = await ask(page, `rules=${rule.code}`);
  await open(page, "/lineage");
  await switchOn(page, rule.code);
  await expect(page).toHaveURL(new RegExp(`rules=${rule.code}`));

  // The gate, the notice about the score, and the amount that is called phantom.
  const gate = page.locator('[data-state="origin"]');
  await expect(gate).toHaveCount(1);
  await expect(gate).toContainText("1 rule off");
  await expect(page.getByText(/data are worse/i)).toBeVisible();
  await expect(page.getByTestId("blast-legend")).toBeVisible();
  await expect(page.locator("main")).not.toContainText(/lost revenue/i);
  if (measure) await expect(page.getByTestId("blast-summary")).toContainText("Phantom amount");

  const direct = selection.blast?.metrics.find((m) => m.effect === "direct");
  if (direct && (rule.phantom?.value ?? 0) > 0) {
    await expect(page.getByTestId(`lineage-badge-metric.${direct.id}`)).toContainText(/phantom/);
  } else if (measure) {
    // A rule whose records do not count in the KPI says so instead of showing nothing.
    await expect(page.getByTestId("blast-why")).toContainText(/do not count|usable amount/);
  }
  await expect(page.getByTestId("lineage-graph").locator(".blast-edge").first()).toBeAttached();

  await expectAccessible(page);

  // A second rule, and then none again, with the keyboard only.
  const other = rules.find((r) => r.code !== rule.code);
  if (other) {
    await switchOn(page, other.code);
    await expect(page).toHaveURL(/rules=[^&]*%2C|rules=[^&]*,/);
    await checkbox(page, other.code).press("Space");
    await expect(checkbox(page, other.code)).not.toBeChecked();
  }
  await page.getByRole("button", { name: "Clear" }).press("Enter");
  await expect(page).not.toHaveURL(/rules=/);
  await expect(page.getByTestId("blast-summary")).toHaveCount(0);
  expect(problems).toEqual([]);
});

test("a number of the summary opens the Explain drawer and gives the focus back", async ({
  page,
}) => {
  const { rules } = await ask(page, "");
  await open(page, `/lineage?rules=${richest(rules).code}`);
  await expect(page.getByTestId("blast-summary")).toBeVisible();
  const number = page.getByTestId("blast-summary").locator("[data-num]").first();
  await number.focus();
  await page.keyboard.press("Enter");
  const drawer = page.getByRole("dialog");
  await expect(drawer).toBeVisible();
  await expect(drawer.getByRole("status", { name: "Loading" })).toHaveCount(0);
  await expect(drawer.getByRole("alert")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();
  await expect(number).toBeFocused();
});

test("the tables hold the numbers of the badges", async ({ page }) => {
  const { rules } = await ask(page, "");
  const code = richest(rules).code;
  const selection = await ask(page, `rules=${code}`);
  await open(page, `/lineage?rules=${code}`);
  const section = page.locator("section", {
    has: page.getByRole("heading", { name: "Numbers behind the graph" }),
  });
  await expect(section).toBeVisible();
  await section.getByRole("button", { name: /Show as table.*metrics/ }).click();
  const metrics = section.getByRole("table", {
    name: "Effect of the selected rules on the metrics",
  });
  await expect(metrics.getByRole("row")).toHaveCount((selection.blast?.metrics.length ?? 0) + 1);
  await section.getByRole("button", { name: /Show as table.*Nodes/ }).click();
  await expect(
    section.getByRole("table", { name: "Nodes reached by the selected rules" }),
  ).toBeVisible();
  await expectAccessible(page);
});

test("a link with a rule the profile does not have says so and keeps the page usable", async ({
  page,
}) => {
  const problems = watchConsole(page);
  const { rules } = await ask(page, "");
  await page.goto("/lineage?rules=ZZ9");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  const alert = page.getByRole("alert");
  await expect(alert).toContainText("ZZ9");
  await expect(alert).toContainText(rules.map((r) => r.code).join(", "));
  await expect(page.getByTestId("blast-summary")).toHaveCount(0);
  await expect(page.getByTestId("lineage-graph")).toBeVisible();
  await expectAccessible(page);

  const code = richest(rules).code;
  await switchOn(page, code);
  await expect(page).toHaveURL(new RegExp(`rules=${code}`));
  await expect(page).not.toHaveURL(/ZZ9/);
  await expect(page.getByRole("alert")).toHaveCount(0);
  // The browser reports the failed request of the unknown code, if the page had made one.
  expect(problems.filter((p) => !/Failed to load resource/.test(p))).toEqual([]);
});

test("the second profile has its own rules and the same behaviour", async ({ page }) => {
  const answer = await page.request.get(`/api/v1/lineage/blast-radius?profile=${SECOND}`);
  test.skip(!answer.ok(), "the second profile has no published data");
  const { rules } = (await answer.json()) as Blast;
  const problems = watchConsole(page);
  await open(page, `/lineage?profile=${SECOND}`);
  await expect(page.getByRole("checkbox")).toHaveCount(rules.length);
  await expect(page.locator("main")).not.toContainText(
    /\b(rental|rented|car|cars|vehicles?|fleet)\b/i,
  );
  await switchOn(page, richest(rules).code);
  await expect(page).toHaveURL(new RegExp(`profile=${SECOND}`));
  await expect(page.locator("main")).not.toContainText(/lost revenue/i);
  await expect(page.locator('[data-state="origin"]')).toContainText("1 rule off");
  await expectAccessible(page);
  expect(problems).toEqual([]);
});

test("nothing scrolls sideways at 1280 px, with and without a selection", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  const { rules } = await ask(page, "");
  await open(page, "/lineage");
  expect(await noSidewaysScroll(page)).toBe(true);
  await switchOn(page, richest(rules).code);
  const other = rules.find((r) => r.rows.value > 0 && r.code !== richest(rules).code);
  if (other) await switchOn(page, other.code);
  expect(await noSidewaysScroll(page)).toBe(true);
  await expect(page.getByTestId("blast-summary")).toBeInViewport({ ratio: 0.01 });
  const box = await page.getByTestId("lineage-graph").boundingBox();
  expect((box?.x ?? 0) + (box?.width ?? 0)).toBeLessThanOrEqual(1280);
});
