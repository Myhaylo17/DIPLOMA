/**
 * Renaming and deleting saved scenarios. One scenario is really written and deleted again; the other
 * tests answer in the browser. Never more than one real one: the other files share the database.
 */
import { expect, type Page, test } from "@playwright/test";
import { expectAccessible, expectNoSidewaysScroll, open, watchConsole } from "./helpers";

interface Saved {
  id: string;
  name: string;
}
const ROUTE = "/api/v1/whatif/scenarios";

async function leversOf(page: Page) {
  const meta = (await (await page.request.get("/api/v1/meta/schema")).json()) as {
    dimensions: { id: string; values: string[] }[];
    whatif: { levers: { id: string; by: string | null; max: number }[] };
  };
  const [lever] = meta.whatif.levers;
  if (!lever) throw new Error("the profile has no levers");
  const key = meta.dimensions.find((d) => d.id === lever.by)?.values[0] ?? "*";
  return { [lever.id]: { [key]: lever.max / 4 } };
}

/** Two scenarios with real results that exist only in this browser. */
async function offerTwo(page: Page): Promise<Saved[]> {
  const levers = await leversOf(page);
  const result: unknown = await (
    await page.request.post("/api/v1/whatif/simulate", { data: { levers } })
  ).json();
  const all = ["First plan", "Second plan with a name that needs more than one line"].map(
    (name, i) => ({
      id: `stub-${i}`,
      name,
      profile: "any",
      created_at: `2026-01-0${i + 1}T00:00:00Z`,
      data_version: (result as { data_version: string }).data_version,
      stale: false,
      levers,
      use_elasticity: true,
      filters: {},
      result,
    }),
  );
  let list = all;
  await page.route(`**${ROUTE}*`, (route) => route.fulfill({ json: { scenarios: list } }));
  await page.route(`**${ROUTE}/*`, (route) => {
    // The name is taken, and the deleted one was deleted by somebody else before.
    if (route.request().method() === "PATCH") {
      const message = "A scenario with this name already exists.";
      return route.fulfill({
        status: 409,
        json: { code: "scenario_name_exists", message, trace_id: "t" },
      });
    }
    list = all.slice(0, 1);
    const message = "The profile has no such scenario.";
    return route.fulfill({
      status: 404,
      json: { code: "unknown_scenario", message, trace_id: "t" },
    });
  });
  return all;
}

test("a scenario is renamed and deleted from the keyboard, in the database as well", async ({
  page,
}) => {
  const problems = watchConsole(page);
  const stamp = Date.now();
  const [name, renamed] = [`E2E plan ${stamp}`, `E2E plan renamed ${stamp}`];
  const saved = (await (
    await page.request.post(ROUTE, { data: { name, levers: await leversOf(page) } })
  ).json()) as Saved;
  const stored = async () =>
    ((await (await page.request.get(ROUTE)).json()) as { scenarios: Saved[] }).scenarios.find(
      (s) => s.id === saved.id,
    )?.name;
  try {
    await open(page, `/scenarios?compare=${saved.id}`);
    await page.getByRole("button", { name: `Rename ${name}` }).focus();
    await page.keyboard.press("Enter");
    const field = page.getByRole("dialog").getByRole("textbox", { name: "Name" });
    await expect(field).toBeFocused();
    await expectAccessible(page);
    await page.keyboard.type(renamed);
    await page.keyboard.press("Enter");
    await expect(page.getByRole("status").filter({ hasText: "is now called" })).toBeVisible();
    await expect(page.getByRole("button", { name: `Rename ${renamed}` })).toBeFocused();
    expect(await stored()).toBe(renamed);
    await expect(page).toHaveURL(new RegExp(saved.id));

    await page.getByRole("button", { name: `Delete ${renamed}` }).focus();
    await page.keyboard.press("Enter");
    const question = page.getByRole("alertdialog");
    await expect(question).toContainText(renamed);
    await expect(question).toContainText("cannot be undone");
    await expect(question.getByRole("button", { name: "Cancel" })).toBeFocused();
    await expectAccessible(page);
    await page.keyboard.press("Tab");
    await page.keyboard.press("Enter");
    await expect(page.getByRole("status").filter({ hasText: "was deleted" })).toBeVisible();
    await expect(page.getByRole("group", { name: "Saved scenarios" })).toBeFocused();
    await expect(page).not.toHaveURL(new RegExp(saved.id));
    expect(await stored()).toBeUndefined();
    await expectAccessible(page);
    expect(problems).toEqual([]);
  } finally {
    await page.request.delete(`${ROUTE}/${saved.id}`);
  }
});

for (const width of [320, 375, 1280]) {
  test(`a taken name and a lost scenario are explained at ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    const [first, second] = await offerTwo(page);
    if (!first || !second) throw new Error("two scenarios were offered");
    await open(page, `/scenarios?compare=${first.id},${second.id}`);
    await expectNoSidewaysScroll(page);
    await page.getByRole("button", { name: `Rename ${second.name}` }).click();
    await page.keyboard.type(first.name);
    await page.keyboard.press("Enter");
    await expect(page.getByRole("alert")).toContainText("already exists");
    await expect(page.getByRole("textbox", { name: "Name" })).toBeFocused();
    await expectAccessible(page);
    await expectNoSidewaysScroll(page);
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);

    await page.getByRole("button", { name: `Delete ${second.name}` }).click();
    await page.getByRole("button", { name: "Delete scenario" }).click();
    await expect(page.getByText(/no longer exists/)).toBeVisible();
    await expectAccessible(page);
    await page.getByRole("button", { name: "Back to the list" }).click();
    await expect(page.getByRole("button", { name: `Delete ${second.name}` })).toHaveCount(0);
    await expect(page).not.toHaveURL(new RegExp(second.id));
  });
}

test("the list of the simulator has the same actions", async ({ page }) => {
  const [first] = await offerTwo(page);
  await open(page, "/what-if");
  const trigger = page.getByRole("button", { name: `Delete ${first?.name}` });
  await trigger.click();
  await expectAccessible(page);
  await page.keyboard.press("Escape");
  await expect(trigger).toBeFocused();
});
