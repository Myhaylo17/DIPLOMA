/** The simulator says how sure it is: no chance without a distribution, and the error it once made. */
import { expect, type Page, test } from "@playwright/test";
import { check, open, watchConsole } from "./helpers";

interface Schema {
  whatif: { levers: { id: string }[] } | null;
}
interface Answer {
  profit: { uncertain: boolean; median: { value: number } } | null;
}
interface Backtest {
  status: string;
  result: { revenue: Outcome; profit: Outcome | null } | null;
}
interface Outcome {
  wape: { value: number } | null;
}

/** Shown as a warning from here on: the target of the knowledge base for the error (E4). */
const WAPE_TARGET = 0.15;

const card = (page: Page, name: RegExp) => page.getByRole("region", { name });

/** A lever that moves only what the model takes as known; which one it is depends on the data. */
async function certainLever(page: Page): Promise<string | null> {
  const meta = (await (await page.request.get("/api/v1/meta/schema")).json()) as Schema;
  for (const { id } of meta.whatif?.levers ?? []) {
    const levers = { [id]: { "*": 0.01 } };
    const answer = (await (
      await page.request.post("/api/v1/whatif/simulate", { data: { levers } })
    ).json()) as Answer;
    if (answer.profit && !answer.profit.uncertain && answer.profit.median.value !== 0) {
      return JSON.stringify(levers);
    }
  }
  return null;
}

test("a change without a distribution has no probability and no interval", async ({ page }) => {
  const levers = await certainLever(page);
  test.skip(levers === null, "every lever of this data set is uncertain");
  const problems = watchConsole(page);
  await open(page, `/what-if?levers=${encodeURIComponent(levers ?? "")}`);
  for (const name of [/^Probability Δ/, /^95% CI/]) {
    await expect(card(page, name)).toContainText("every simulated year gives the same change");
    await expect(card(page, name)).not.toContainText("%share");
    await expect(card(page, name).getByRole("button")).toHaveCount(0);
  }
  await expect(page.getByText("> 99.9%")).toHaveCount(0);
  await check(page);
  expect(problems).toEqual([]);
});

test("the simulator names the error of its backtest for the outcome on screen", async ({
  page,
}) => {
  const backtest = (await (await page.request.get("/api/v1/whatif/backtest")).json()) as Backtest;
  test.skip(backtest.status !== "ok" || !backtest.result, "nothing to replay in this data set");
  for (const outcome of ["revenue", "profit"] as const) {
    const wape = backtest.result?.[outcome]?.wape?.value;
    if (wape === undefined) continue;
    await open(page, `/what-if?outcome=${outcome}`);
    const note = page.getByRole("note", { name: "Backtest error" });
    await expect(note).toContainText(`missed by ${(wape * 100).toFixed(1)}%`);
    await expect(note.getByText("Do not plan on the exact amount.")).toHaveCount(
      wape > WAPE_TARGET ? 1 : 0,
    );
    await check(page);
  }
  await page.getByRole("link", { name: "See the backtest" }).click();
  await expect(page).toHaveURL(/\/backtest/);
});
