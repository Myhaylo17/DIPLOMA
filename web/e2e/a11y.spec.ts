/**
 * What axe does not check: the title of every page, the focus after a move, the reflow at 400 %
 * zoom (WCAG 1.4.10) and the way of the keyboard through the lineage graph.
 */
import { expect, type Page, test } from "@playwright/test";
import { open } from "./helpers";

/** Path and label of the pages of the menu, as the application lists them. */
const pagesOf = (page: Page) =>
  page
    .getByRole("navigation")
    .first()
    .getByRole("link")
    .evaluateAll((all) =>
      all.map((a) => ({
        path: new URL((a as HTMLAnchorElement).href).pathname,
        name: a.getAttribute("title") ?? "",
      })),
    );

test("every page has its own title, and a move puts the focus on its heading", async ({ page }) => {
  await open(page, "/");
  const pages = await pagesOf(page);
  expect(pages.length).toBeGreaterThan(5);
  const titles = new Set<string>();
  for (const { name } of [...pages.slice(1), ...pages.slice(0, 1)]) {
    await page.getByRole("link", { name, exact: true }).first().click();
    const heading = page.getByRole("heading", { level: 1, name, exact: true });
    await expect(heading).toBeFocused();
    await expect(page).toHaveTitle(new RegExp(`^${name.replace(/[^\w &-]/g, ".")} · `));
    titles.add(await page.title());
  }
  expect(titles.size).toBe(pages.length);
});

for (const width of [320, 375]) {
  test(`no page is wider than a window of ${width} px`, async ({ page }) => {
    test.setTimeout(120_000);
    await page.setViewportSize({ width, height: 800 });
    await open(page, "/");
    const tooWide: string[] = [];
    const paths = (await pagesOf(page)).map((p) => p.path);
    for (const path of [...paths, "/tree?view=bridge", "/tree?view=concentration"]) {
      await open(page, path);
      const over = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      if (over > 0) tooWide.push(`${path}: ${over} px`);
    }
    expect(tooWide).toEqual([]);
  });
}

test("the lineage graph is one stop of the Tab key before the rules", async ({ page }) => {
  await open(page, "/lineage");
  const graph = page.getByTestId("lineage-graph");
  const reachable = graph.locator("[data-node][tabindex='0']");
  await expect(reachable).toHaveCount(1);
  await reachable.focus();
  const id = await reachable.getAttribute("data-node");
  await page.keyboard.press("ArrowRight");
  await expect(reachable).toBeFocused();
  expect(await reachable.getAttribute("data-node")).not.toBe(id);
  // The buttons of the viewport and the credit of the library, then the first rule.
  let stops = 0;
  while (
    stops < 10 &&
    !(await page.evaluate(() =>
      document.activeElement?.matches("[type=checkbox], [role=checkbox]"),
    ))
  ) {
    await page.keyboard.press("Tab");
    stops += 1;
  }
  expect(stops).toBeLessThanOrEqual(6);
});
