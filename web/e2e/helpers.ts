import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";

/** Collects everything the browser complains about; a page must stay silent. */
export function watchConsole(page: Page): string[] {
  const problems: string[] = [];
  page.on("console", (message) => {
    if (["error", "warning"].includes(message.type())) problems.push(message.text());
  });
  page.on("pageerror", (error) => problems.push(error.message));
  return problems;
}

/** Opens a page and waits until its data and charts are on screen. */
export async function open(page: Page, url: string): Promise<void> {
  await page.goto(url);
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.getByRole("status", { name: "Loading" })).toHaveCount(0);
  await expect(page.locator("[aria-busy=true]")).toHaveCount(0);
  await expect(page.getByRole("alert")).toHaveCount(0);
}

/**
 * WCAG 2.1 A and AA on our own components. Only the inside of third-party drawings is left out:
 * the ECharts SVG (its wrapper with the text alternative is checked) and React Flow's edge layer.
 */
export async function expectAccessible(page: Page, within = "body"): Promise<void> {
  const { violations } = await new AxeBuilder({ page })
    .include(within)
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .exclude("[data-chart] svg")
    .exclude(".react-flow__edges")
    .exclude(".react-flow__attribution")
    .analyze();
  const found = violations.map((v) => ({
    rule: v.id,
    nodes: v.nodes.map((n) => `${n.target.join(" ")}: ${n.failureSummary ?? ""}`),
  }));
  expect(found).toEqual([]);
}

/**
 * Something to compare on a database nobody has saved into: real simulation results, handed to the
 * page in place of the saved list. Nothing is written.
 */
export async function offerScenarios(page: Page): Promise<void> {
  const saved = (await (await page.request.get("/api/v1/whatif/scenarios")).json()) as {
    scenarios: unknown[];
  };
  if (saved.scenarios.length >= 2) return;
  const meta = (await (await page.request.get("/api/v1/meta/schema")).json()) as {
    dimensions: { id: string; values: string[] }[];
    whatif: { levers: { id: string; by: string | null; max: number }[] };
  };
  const scenarios: unknown[] = [];
  for (const [i, lever] of meta.whatif.levers.slice(0, 3).entries()) {
    const key = meta.dimensions.find((d) => d.id === lever.by)?.values[0] ?? "*";
    const body = { levers: { [lever.id]: { [key]: lever.max / 4 } }, use_elasticity: true };
    const result = (await (
      await page.request.post("/api/v1/whatif/simulate", { data: body })
    ).json()) as { data_version: string };
    scenarios.push({
      ...body,
      id: `smoke-${i}`,
      name: `Smoke scenario ${i + 1}`,
      profile: "any",
      created_at: `2026-01-0${i + 1}T00:00:00Z`,
      data_version: result.data_version,
      stale: false,
      filters: {},
      result,
    });
  }
  await page.route("**/api/v1/whatif/scenarios*", (route) =>
    route.fulfill({ json: { scenarios } }),
  );
}

/** The page itself never scrolls sideways; a wide table scrolls in its own box (WCAG 1.4.10). */
export async function expectNoSidewaysScroll(page: Page): Promise<void> {
  const over = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(over).toBeLessThanOrEqual(0);
}

/** Accessible, and neither the page nor the window scrolls sideways, on a laptop and a phone. */
export async function check(page: Page): Promise<void> {
  const size = page.viewportSize();
  for (const width of [375, 1280]) {
    await page.setViewportSize({ width, height: 800 });
    // The charts follow the new width a moment later.
    await expect(() => expectNoSidewaysScroll(page)).toPass({ timeout: 5_000 });
    const windows = page.locator("[role=dialog],[role=alertdialog]");
    for (const box of await windows.all()) {
      expect(await box.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
    }
    await expectAccessible(page);
  }
  if (size) await page.setViewportSize(size);
}
