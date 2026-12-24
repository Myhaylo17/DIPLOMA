import { expect, test } from "@playwright/test";
import { expectAccessible, open, watchConsole } from "./helpers";

/**
 * Another domain through the same pages (KB §1.1). It needs the second profile published from the
 * fixture: `kpitree-etl flat --profile hotel_bookings --source tests/fixtures/flat_bookings.csv`.
 */
const PROFILE = "hotel_bookings";
/** Words and the currency of the pilot domain. */
const PILOT = /\b(rental|rented|car|cars|vehicles?|fleet|branch(es)?)\b|₴|UAH/i;

test("the second profile renders every page it has, in its own words", async ({ page }) => {
  const answer = await page.request.get(`/api/v1/meta/schema?profile=${PROFILE}`);
  test.skip(!answer.ok(), "the second profile has no published data");
  const meta = (await answer.json()) as { profile: { label: string } };
  const problems = watchConsole(page);

  await open(page, "/");
  await page.getByRole("combobox", { name: /^Profile/ }).click();
  await page.getByRole("option", { name: meta.profile.label }).click();
  await expect(page).toHaveURL(new RegExp(`profile=${PROFILE}`));

  for (const path of [
    "/",
    "/tree",
    "/tree?view=bridge",
    "/tree?view=concentration",
    "/quality",
    "/methods",
    "/lineage",
    "/backtest",
    "/what-if",
  ]) {
    await open(page, `${path}${path.includes("?") ? "&" : "?"}profile=${PROFILE}`);
    await expect(page.locator("body")).not.toContainText(PILOT);
    await expectAccessible(page);
  }
  // The last one is a page the profile does not have: it says so and why.
  await expect(page.getByRole("region", { name: "Not available" })).toBeVisible();
  expect(problems).toEqual([]);
});
