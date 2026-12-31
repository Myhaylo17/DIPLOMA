/** Release Diff and the unmeasured price reactions of What-If, in a real browser. */
import { expect, type Page, test } from "@playwright/test";
import { expectAccessible, open, watchConsole } from "./helpers";

interface Release {
  version: string;
  run_id: string | null;
  live: boolean;
}

interface Answer {
  status: "single_release" | "incompatible" | "compared";
  message: string | null;
  base_version: string | null;
  releases: Release[];
  diff: { months: { month: string; revised: boolean }[]; revised_months: { value: number } } | null;
  [key: string]: unknown;
}

const URL_PATH = "/api/v1/audit/release-diff";
const PILOT = /\b(rental|rented|car|cars|vehicles?|fleet|branch(es)?)\b|₴|UAH/i;

/** What the database holds now: S has one release, tier T has the archived ones of the ETL replay. */
async function real(page: Page, query = ""): Promise<Answer> {
  const response = await page.request.get(`${URL_PATH}${query}`);
  expect(response.ok()).toBe(true);
  return (await response.json()) as Answer;
}

/** Hands the page a real answer with something changed in it. */
async function answerWith(page: Page, change: (answer: Answer) => Answer): Promise<void> {
  await page.route(`**${URL_PATH}*`, async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: change((await response.json()) as Answer) });
  });
}

test("the page shows what the database holds, in its own state", async ({ page }) => {
  const problems = watchConsole(page);
  const answer = await real(page);
  await open(page, "/releases");
  if (answer.status === "compared") {
    await expect(page.getByRole("region", { name: "Verdict" })).toBeVisible();
    await expect(page.getByRole("region", { name: "Older release" })).toContainText(
      answer.base_version ?? "",
    );
    await expect(page.getByRole("region", { name: "Live release" })).toBeVisible();
    await expect(page.getByRole("img", { name: /net change per month/ })).toBeVisible();
  } else if (answer.status === "single_release") {
    await expect(page.getByRole("region", { name: "Only one release" })).toContainText(
      answer.message ?? "",
    );
  } else {
    await expect(page.getByRole("region", { name: "Not comparable" })).toBeVisible();
  }
  await expectAccessible(page);
  expect(problems).toEqual([]);
});

test("the page does not scroll sideways at 1280 px", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await open(page, "/releases");
  const wider = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(wider).toBeLessThanOrEqual(0);
});

test("a number of the verdict explains itself and gives focus back", async ({ page }) => {
  const answer = await real(page);
  test.skip(answer.status !== "compared", "this database has no release to compare with");
  await open(page, "/releases");
  const verdict = page.getByRole("region", { name: "Verdict" });
  const number = verdict.locator("[data-num]").first();
  if ((await number.count()) === 0) {
    await expect(verdict).toContainText("did not change in the");
    return;
  }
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

test("a revised month is picked from the table with the keyboard", async ({ page }) => {
  const answer = await real(page);
  const revised = answer.diff?.months.find((m) => m.revised);
  test.skip(!revised, "no month was revised in this database");
  await open(page, "/releases");
  await page.getByRole("button", { name: /^Show as table.*per month/ }).click();
  const pick = page.getByRole("button", { name: /^Show .* only$/ }).first();
  await pick.focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/release_month=\d{4}-\d{2}-01/);
  await expect(page.locator("[aria-busy=true]")).toHaveCount(0);
  await expectAccessible(page);

  await page.getByRole("combobox", { name: /^Month/ }).click();
  await page.getByRole("option", { name: "All months" }).click();
  await expect(page).not.toHaveURL(/release_month=/);
});

test("a single release is calm, not an error", async ({ page }) => {
  await answerWith(page, (a) => ({
    ...a,
    status: "single_release",
    message: "The archive starts with the next publication of different data.",
    diff: null,
    base_version: null,
    releases: a.releases.filter((r) => r.live),
  }));
  await open(page, "/releases");
  await expect(page.getByRole("region", { name: "Only one release" })).toContainText(
    "The archive starts with the next publication",
  );
  await expect(page.getByRole("combobox", { name: /^Compare live with/ })).toHaveCount(0);
  await expectAccessible(page);
});

test("an incompatible release gives its reason and keeps the picker", async ({ page }) => {
  const answer = await real(page);
  test.skip(answer.releases.length < 2, "this database has no archived release");
  await answerWith(page, (a) => ({
    ...a,
    status: "incompatible",
    message: "The older release lacks a column that the profile reads.",
    diff: null,
  }));
  await open(page, "/releases");
  await expect(page.getByRole("region", { name: "Not comparable" })).toContainText(
    "lacks a column",
  );
  await expect(page.getByRole("combobox", { name: /^Compare live with/ })).toBeVisible();
  await expectAccessible(page);
});

test("nothing revised, and a month that nets to zero, both read correctly", async ({ page }) => {
  const answer = await real(page);
  test.skip(answer.status !== "compared", "this database has no release to compare with");
  await answerWith(page, (a) => {
    const diff = a.diff as unknown as Record<string, unknown> & {
      months: { revised: boolean }[];
      metrics: { revised_months: { value: number }; change: { value: number } }[];
      revised_months: { value: number };
    };
    return {
      ...a,
      diff: {
        ...diff,
        revised_months: { ...diff.revised_months, value: 0 },
        metrics: diff.metrics.map((m) => ({
          ...m,
          revised_months: { ...m.revised_months, value: 0 },
          change: { ...m.change, value: 0 },
        })),
        months: diff.months.map((m) => ({ ...m, revised: false })),
      } as unknown as Answer["diff"],
    };
  });
  await open(page, "/releases");
  await expect(page.getByRole("region", { name: "Verdict" })).toContainText(
    "did not change in the",
  );
  await expect(page.getByRole("heading", { name: "Which factor moved" })).toHaveCount(0);
  await expectAccessible(page);
});

test("an unknown release in a link gives the text of the API and a way back", async ({ page }) => {
  await page.goto("/releases?base_version=0000000000000000");
  const alert = page.getByRole("alert");
  await expect(alert).toBeVisible();
  await expect(alert).toContainText("422");
  await page.getByRole("button", { name: /^Back to the newest release/ }).click();
  await expect(page).not.toHaveURL(/base_version=/);
  await expect(page.getByRole("alert")).toHaveCount(0);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Release Diff");
});

test("the second profile has the page too, in its own words", async ({ page }) => {
  const profile = "hotel_bookings";
  const known = await page.request.get(`/api/v1/meta/schema?profile=${profile}`);
  test.skip(!known.ok(), "the second profile has no published data");
  await open(page, `/releases?profile=${profile}`);
  await expect(page.locator("main")).not.toContainText(PILOT);
  await expectAccessible(page);
});

test("the What-If cards say what rests on a reaction the data do not show", async ({ page }) => {
  const meta = (await (await page.request.get("/api/v1/meta/schema")).json()) as {
    dimensions: { id: string; values: string[] }[];
    whatif: { levers: { id: string; by: string | null; max: number }[] };
  };
  const [lever] = meta.whatif.levers;
  if (!lever) throw new Error("the profile has no lever");
  const key = meta.dimensions.find((d) => d.id === lever.by)?.values[0] ?? "*";
  const levers = encodeURIComponent(JSON.stringify({ [lever.id]: { [key]: lever.max / 4 } }));

  await page.route("**/api/v1/whatif/simulate*", async (route) => {
    const response = await route.fetch();
    const body = (await response.json()) as { elasticity: { group: string }[] };
    const group = body.elasticity[0]?.group ?? "";
    await route.fulfill({
      response,
      json: { ...body, unmeasured: { groups: [group], leading: true } },
    });
  });
  await open(page, `/what-if?levers=${levers}`);
  const banner = page.getByRole("status").filter({ hasText: "the price effect rests on" });
  await expect(banner).toContainText("At least half of the price effect rests on");
  await expect(banner).toContainText(
    "the interval covers chance in the data, not a systematic error",
  );
  await expect(banner).not.toContainText(/most|forecast/i);
  const marks = page.getByRole("note").filter({ hasText: "Reaction not measured" });
  expect(await marks.count()).toBeGreaterThanOrEqual(3);
  await expectAccessible(page);

  const link = banner.getByRole("link", { name: "See the break-even below" });
  if ((await link.count()) > 0) {
    await link.focus();
    await page.keyboard.press("Enter");
    await expect(page.locator("#robustness")).toBeFocused();
  }
});

test("the What-If warning stays away without levers", async ({ page }) => {
  await page.route("**/api/v1/whatif/simulate*", async (route) => {
    const response = await route.fetch();
    const body = (await response.json()) as { elasticity: { group: string }[] };
    const group = body.elasticity[0]?.group ?? "";
    await route.fulfill({
      response,
      json: { ...body, unmeasured: { groups: [group], leading: true } },
    });
  });
  await open(page, "/what-if");
  await expect(page.getByText("No levers moved.")).toBeVisible();
  await expect(page.getByText(/the price effect rests on/)).toHaveCount(0);
  await expect(page.getByText("Reaction not measured")).toHaveCount(0);
  // The only note there is names the error of the backtest, which does not depend on a lever.
  await expect(
    page.getByRole("note").and(page.locator(":not([aria-label='Backtest error'])")),
  ).toHaveCount(0);
});
