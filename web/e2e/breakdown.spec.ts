/** What changed behind the factors that have one value for the whole selection, on both profiles. */
import { expect, type Page, test } from "@playwright/test";
import { expectAccessible, expectNoSidewaysScroll, open, watchConsole } from "./helpers";

interface Breakdown {
  factors: string[];
  measure_label: string;
  dimension_label: string;
  rows: { label: string }[];
}
interface Answer {
  scopes: { id: string; label: string; verdict: string }[];
  shared_factor_breakdown: Breakdown[];
}

async function openAnswer(page: Page, url: string): Promise<Answer> {
  const [response] = await Promise.all([
    page.waitForResponse((r) => r.url().includes("/api/v1/decomposition/concentration") && r.ok()),
    open(page, url),
  ]);
  return (await response.json()) as Answer;
}

async function profiles(page: Page): Promise<string[]> {
  const meta = (await (await page.request.get("/api/v1/meta/schema")).json()) as {
    profiles: { id: string; available?: boolean }[];
  };
  return meta.profiles.filter((p) => p.available !== false).map((p) => p.id);
}

test("every shared factor opens its own tables, on every profile", async ({ page }) => {
  test.setTimeout(90_000);
  const problems = watchConsole(page);
  const ids = await profiles(page);
  expect(ids.length).toBeGreaterThan(0);
  let seen = 0;
  for (const profile of ids) {
    const answer = await openAnswer(page, `/tree?view=concentration&profile=${profile}`);
    const of = (id: string) => answer.shared_factor_breakdown.filter((b) => b.factors.includes(id));
    const box = page.getByTestId("shared-breakdown");
    await expect(box).toHaveCount(0);
    for (const factor of answer.scopes.filter((s) => of(s.id).length > 0)) {
      const link = page.getByRole("button", { name: `What changed behind ${factor.label}` });
      await link.focus();
      await page.keyboard.press("Enter");
      await expect(box).toBeFocused();
      await expect(box.getByRole("table")).toHaveCount(of(factor.id).length);
      for (const b of of(factor.id)) {
        const table = box.getByRole("table", {
          name: `${b.measure_label} by ${b.dimension_label}`,
        });
        // The head and the total besides the rows.
        await expect(table.getByRole("row")).toHaveCount(b.rows.length + 2);
      }
      await expectAccessible(page);
      seen += 1;
    }
  }
  expect(seen).toBeGreaterThan(0);
  expect(problems).toEqual([]);
});

test("a figure of the total explains itself and gives the focus back", async ({ page }) => {
  const answer = await openAnswer(page, "/tree?view=concentration");
  const factor = answer.shared_factor_breakdown[0]?.factors[0];
  test.skip(!factor, "this database has no shared factor");
  await open(page, `/tree?view=concentration&conc_scope=${factor}`);
  const figure = page
    .getByTestId("shared-breakdown")
    .getByRole("button", { name: /^Total, Change:/ })
    .first();
  await figure.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("dialog")).toBeVisible();
  await expect(page.getByRole("dialog").getByRole("alert")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(figure).toBeFocused();
});

for (const width of [320, 375, 1280]) {
  test(`the tables do not widen the page at ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    const answer = await openAnswer(page, "/tree?view=concentration");
    const factors = new Set(answer.shared_factor_breakdown.flatMap((b) => b.factors));
    for (const factor of factors) {
      await open(page, `/tree?view=concentration&conc_scope=${factor}`);
      await expect(page.getByTestId("shared-breakdown")).toBeVisible();
      await expectNoSidewaysScroll(page);
    }
    await expectAccessible(page);
  });
}
