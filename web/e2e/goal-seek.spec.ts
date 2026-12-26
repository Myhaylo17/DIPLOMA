/**
 * Goal seek and the marks of the tornado. What a database can answer differs (a short history
 * measures no price reaction), so each test asks the API first which levers it can use.
 */
import { expect, type Locator, type Page, test } from "@playwright/test";
import { expectAccessible, expectNoSidewaysScroll, open, watchConsole } from "./helpers";

interface Num {
  value: number;
  explain_key: string;
}
interface Answer {
  status: "solved" | "unreachable" | "refused";
  message: string;
  target: Num | null;
  levers_on_step: Record<string, Record<string, number>> | null;
}
interface Bar {
  lever: string;
  lever_label: string;
  key: string;
  unmeasured: boolean;
  notice: string | null;
}
const GOAL = "/api/v1/whatif/goal-seek";

const ask = async (page: Page, data: object): Promise<Answer> =>
  (await (await page.request.post(GOAL, { data })).json()) as Answer;
const bars = async (page: Page): Promise<Bar[]> =>
  (
    (await (
      await page.request.post("/api/v1/whatif/simulate", { data: { levers: {} } })
    ).json()) as { tornado: Bar[] }
  ).tornado;

/** A lever value and a percentage for which the API gives this status. */
async function find(page: Page, status: Answer["status"], percents: number[]) {
  for (const bar of await bars(page)) {
    for (const percent of percents) {
      const answer = await ask(page, {
        metric: "revenue",
        lever: bar.lever,
        key: bar.key,
        target_delta_pct: percent / 100,
        levers: {},
      });
      if (answer.status === status) return { bar, percent, answer };
    }
  }
  throw new Error(`no lever of this database is ${status}`);
}

const panel = (page: Page): Locator =>
  page.locator("section.panel").filter({ has: page.getByRole("heading", { name: /^Goal Seek/ }) });

async function seek(page: Page, bar: Bar, percent: number): Promise<void> {
  await panel(page)
    .getByRole("combobox", { name: /^Lever/ })
    .click();
  const meta = (await (await page.request.get("/api/v1/meta/schema")).json()) as {
    dimensions: { value_labels: Record<string, string> }[];
  };
  const key = meta.dimensions.map((d) => d.value_labels[bar.key]).find(Boolean) ?? bar.key;
  const name = bar.key === "*" ? bar.lever_label : `${bar.lever_label} ${key}`;
  await page.getByRole("option", { name, exact: true }).click();
  await panel(page).getByRole("spinbutton", { name: "Change by" }).fill(String(percent));
  await page.keyboard.press("Enter");
}

test("a solved search is asked for once, explained and applied to the sliders", async ({
  page,
}) => {
  const problems = watchConsole(page);
  const { bar, percent, answer } = await find(page, "solved", [0.5, 2]);
  await open(page, "/what-if");
  let asked = 0;
  page.on("request", (r) => {
    if (r.url().includes(GOAL)) asked += 1;
  });
  await seek(page, bar, percent);
  await expect(panel(page).getByText("Found", { exact: true })).toBeVisible();
  expect(asked).toBe(1);
  await expectAccessible(page);

  // The number explains itself through the real route.
  const value = panel(page).getByRole("button", { name: /^Exact lever value/ });
  await value.click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await expect(page.getByRole("dialog").getByRole("alert")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(value).toBeFocused();

  const apply = panel(page).getByRole("button", { name: "Apply to sliders" });
  await apply.focus();
  const simulated = page.waitForResponse(
    (r) =>
      r.url().includes("/api/v1/whatif/simulate") &&
      JSON.stringify(
        (JSON.parse(r.request().postData() ?? "{}") as Answer & { levers: object }).levers,
      ) === JSON.stringify(answer.levers_on_step),
  );
  await page.keyboard.press("Enter");
  expect((await simulated).ok()).toBe(true);
  await expect(panel(page).getByText(/^The sliders stand at this answer/)).toBeVisible();
  await expect
    .poll(() => JSON.parse(new URL(page.url()).searchParams.get("levers") ?? "{}") as object)
    .toEqual(answer.levers_on_step);

  // Another question makes the answer outdated, and an outdated one cannot be applied.
  await panel(page)
    .getByRole("spinbutton")
    .fill(String(percent + 1));
  await expect(panel(page).getByText("Outdated", { exact: true })).toBeVisible();
  await expect(apply).toHaveCount(0);
  expect(asked).toBe(1);
  await expectAccessible(page);
  expect(problems).toEqual([]);
});

test("a target out of reach and a refused one are explained, not failed", async ({ page }) => {
  const problems = watchConsole(page);
  const far = await find(page, "unreachable", [500]);
  await open(page, "/what-if");
  await seek(page, far.bar, far.percent);
  await expect(panel(page).getByText("Out of reach", { exact: true })).toBeVisible();
  await expect(panel(page).getByRole("button", { name: /^Largest Δ/ })).toBeVisible();
  await expectAccessible(page);

  const unmeasured = (await bars(page)).find((b) => b.unmeasured);
  if (unmeasured) {
    await seek(page, unmeasured, 1);
    await expect(panel(page).getByText("No answer", { exact: true })).toBeVisible();
    await expectAccessible(page);
  }
  // The other target metric: the API says why it cannot be used.
  await panel(page)
    .getByRole("combobox", { name: /^Target/ })
    .click();
  await page.getByRole("option").last().click();
  await panel(page).getByRole("button", { name: "Find the value" }).click();
  await expect(panel(page).getByText("No answer", { exact: true })).toBeVisible();
  await expect(panel(page).getByRole("alert")).toHaveCount(0);
  await expect(panel(page).getByRole("button", { name: "Apply to sliders" })).toHaveCount(0);
  expect(problems).toEqual([]);
});

test("a key with an encoded star reaches the explanation of the same number", async ({ page }) => {
  const all = (await bars(page)).find((b) => b.key === "*");
  test.skip(!all, "the profile has no lever for everything");
  const { target } = await ask(page, {
    metric: "revenue",
    lever: all?.lever,
    key: "*",
    target_delta_pct: 0.01,
    levers: {},
  });
  expect(target?.explain_key).toContain("%2A");
  await open(page, "/what-if");
  const explained = await page.evaluate(async (key) => {
    const response = await fetch(`/api/v1/lineage/explain/${encodeURIComponent(key)}`);
    return { status: response.status, body: (await response.json()) as { value?: number } };
  }, target?.explain_key ?? "");
  expect(explained.status).toBe(200);
  expect(explained.body.value).toBeCloseTo(target?.value ?? NaN, 2);
});

for (const width of [320, 375, 1280]) {
  test(`the answer and the tornado with its table fit at ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    const { bar, percent } = await find(page, "solved", [0.5, 2]);
    const marked = (await bars(page)).filter((b) => b.unmeasured);
    await open(page, "/what-if");
    await seek(page, bar, percent);
    await expect(panel(page).getByText("Found", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: /^Show as table.*Effect of each/ }).click();
    const table = page.getByRole("region", { name: /^Effect of each lever/ });
    await expect(table.getByText("Reaction not measured")).toHaveCount(marked.length);
    for (const b of marked) await expect(table.getByText(b.notice ?? "none")).toHaveCount(1);
    await expectNoSidewaysScroll(page);
    await expectAccessible(page);
  });
}

test("a profile without the simulator never asks", async ({ page }) => {
  const meta = (await (await page.request.get("/api/v1/meta/schema")).json()) as {
    profiles: { id: string }[];
  };
  for (const { id } of meta.profiles) {
    const own = (await (await page.request.get(`/api/v1/meta/schema?profile=${id}`)).json()) as {
      whatif?: unknown;
    };
    if (own.whatif) continue;
    await open(page, `/what-if?profile=${id}`);
    await expect(panel(page)).toHaveCount(0);
  }
});
