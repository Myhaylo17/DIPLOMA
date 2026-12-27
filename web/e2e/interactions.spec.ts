/** What unit tests cannot see: real layout, pointer events, canvas hits and focus. */
import { expect, test } from "@playwright/test";
import { expectAccessible, open, watchConsole } from "./helpers";

test("the Explain drawer works from the keyboard and gives focus back", async ({ page }) => {
  await open(page, "/");
  const number = page.locator("main [data-num]").first();
  await number.focus();
  await page.keyboard.press("Enter");
  const drawer = page.getByRole("dialog");
  await expect(drawer).toBeVisible();
  await expect(drawer.getByRole("status", { name: "Loading" })).toHaveCount(0);
  await expect(drawer.getByRole("alert")).toHaveCount(0);
  await expectAccessible(page);
  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();
  await expect(number).toBeFocused();
});

test("the Explain drawer repeats a number in the unit of the page", async ({ page }) => {
  for (const [url, label] of [
    ["/pit-audit", "Valued quantity"],
    ["/quality", "Data Health"],
  ] as const) {
    await open(page, url);
    const number = page
      .locator("main [data-num]", { hasText: /\d/ })
      .and(page.getByRole("button", { name: new RegExp(`^${label}`) }));
    const text = (await number.innerText()).trim();
    expect(text).toMatch(/ days$|%$/);
    await number.click();
    const drawer = page.getByRole("dialog");
    await expect(drawer.getByText(text, { exact: true })).toBeVisible();
  }
});

test("the tree and the waterfall highlight each other", async ({ page }) => {
  await open(page, "/tree");
  const lit = page.locator('[data-highlight="highlighted"]');
  const node = page.locator('[data-testid^="tree-node-"][data-testid*="."]').first();
  await node.hover();
  await expect(node).toHaveAttribute("data-highlight", "highlighted");
  await expect(page.getByRole("tooltip")).toContainText("Effect on ");
  // The branch up to the root is lit as well.
  await expect(page.locator('[data-highlight="path"]').first()).toBeVisible();

  await page.mouse.move(2, 2);
  await expect(lit).toHaveCount(0);
  const box = await page.getByRole("img", { name: /^Waterfall/ }).boundingBox();
  if (!box) throw new Error("no waterfall");
  // The second row is the first factor.
  await page.mouse.move(box.x + box.width / 2, box.y + 64);
  await expect(lit.first()).toBeVisible();
});

test("a lever set with the keyboard goes into the link and changes the answer", async ({
  page,
}) => {
  await open(page, "/what-if");
  await expect(page.getByText("No levers moved.")).toBeVisible();
  const slider = page.getByRole("slider").first();
  await slider.focus();
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("ArrowRight");
  await expect(page).toHaveURL(/levers=/);
  await expect(page.getByText("No levers moved.")).toBeHidden();

  // The link alone reproduces the scenario.
  const card = page.getByRole("region", { name: /^95% CI/ });
  await expect(page.locator("[aria-busy=true]")).toHaveCount(0);
  const answer = await card.innerText();
  await open(page, page.url());
  await expect(slider).toHaveValue("0.02");
  expect(await card.innerText()).toBe(answer);

  await page.getByRole("button", { name: "Reset to Baseline" }).click();
  await expect(page).not.toHaveURL(/levers=/);
});

test("a month of the bridge opens its own decomposition with the same net change", async ({
  page,
}) => {
  await open(page, "/tree?view=bridge&step=yoy");
  // A short history has no month a year earlier, and the page says so.
  await expect(page.getByText(/^No sum is shown|^No month can be compared/)).toBeVisible();
  await expectAccessible(page);
  await page.getByRole("radio", { name: "Month before" }).click();
  await expect(page.getByRole("heading", { name: "Sum over the range" })).toBeVisible();
  const row = page.getByRole("row").nth(3);
  const change = await row
    .getByRole("button", { name: /Explain this number/ })
    .first()
    .innerText();
  await row.getByRole("button", { name: /^Open / }).click();
  await expect(page).not.toHaveURL(/view=bridge/);
  await expect(page.getByTestId("residual")).toHaveText("Residual: 0.00 ₴");
  const ledger = page.getByRole("region", { name: "Reconciliation" });
  await expect(ledger.getByRole("button", { name: /^Sum of the effects/ })).toHaveText(change);
  await page.goBack();
  await expect(page.getByRole("heading", { name: "Factor bridge" })).toBeVisible();
});

test("a break-even explains itself and does not rest on the estimate", async ({ page }) => {
  await open(
    page,
    `/what-if?levers=${encodeURIComponent('{"price":{"COMP":0.1,"ECON":0.1,"PREM":0.1,"SUV":0.1,"VAN":0.1}}')}`,
  );
  await page
    .getByRole("button", { name: /Break-even elasticity/ })
    .first()
    .click();
  const drawer = page.getByTestId("explain-drawer");
  // Part of the formula, one click under the verdict.
  await drawer.getByText("Technical proof").click();
  await expect(drawer.getByText(/does not use the estimated elasticity/)).toBeVisible();
  await expect(drawer.getByText(/sampling error, not bias/)).toBeVisible();
  await expectAccessible(page);
});

test("the save dialog is accessible and closes without saving", async ({ page }) => {
  await open(page, "/what-if");
  // Typed, with a minus sign on the way: the field must not swallow it.
  const field = page.getByRole("spinbutton").first();
  await field.selectText();
  await page.keyboard.type("-5");
  await expect(page.getByRole("slider").first()).toHaveValue("-0.05");
  await page.getByRole("button", { name: "Save Scenario As..." }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await expectAccessible(page);
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toBeHidden();
});

test("filters survive the way to another page", async ({ page }) => {
  const meta = (await (await page.request.get("/api/v1/meta/schema")).json()) as {
    dimensions: { id: string; values: string[] }[];
  };
  const [dim] = meta.dimensions;
  const filters = JSON.stringify({ [dim?.id ?? ""]: dim?.values.slice(0, 2) });
  await open(page, `/?filters=${encodeURIComponent(filters)}`);
  await page.getByRole("link", { name: /^KPI Tree/ }).click();
  await expect(page).toHaveURL(/\/tree\?.*filters=/);
  await expect(page.getByTestId("residual")).toHaveText("Residual: 0.00 ₴");
  await page.getByRole("link", { name: /Methods Lab/ }).click();
  await expect(page).toHaveURL(/\/methods\?.*filters=/);
});

test("the treatment of zeros can be switched there and back, by mouse and by keyboard", async ({
  page,
}) => {
  await open(page, "/tree");
  const group = page.getByRole("radiogroup", { name: "Treatment of zero segments" });
  const [first, second] = [group.getByRole("radio").first(), group.getByRole("radio").last()];
  await expect(first).toBeChecked();
  for (let round = 0; round < 3; round++) {
    await second.click();
    await expect(second).toBeChecked();
    await expect(page).toHaveURL(/zero_mode=/);
    await first.click();
    await expect(first).toBeChecked();
    await expect(second).not.toBeChecked();
  }
  // Safari does not focus a radio button on click.
  await first.focus();
  await page.keyboard.press("ArrowRight");
  await expect(second).toBeChecked();
  await page.keyboard.press("ArrowLeft");
  await expect(first).toBeChecked();
});

test("the tree has a light canvas in a dark system theme, zooms and refits", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "dark" });
  await open(page, "/tree");
  const canvas = page.locator(".react-flow");
  await expect(canvas).toHaveCSS("background-color", "rgb(248, 250, 252)");

  const view = page.locator(".react-flow__viewport");
  const transform = () => view.evaluate((e) => getComputedStyle(e).transform);
  const fitted = await transform();
  await page.getByRole("button", { name: "Zoom in" }).click();
  await expect.poll(transform).not.toBe(fitted);
  await page.getByRole("button", { name: "Fit the tree" }).click();
  await expect.poll(transform).toBe(fitted);

  // Every node is inside the canvas again after the window changes.
  await page.setViewportSize({ width: 1024, height: 800 });
  await expect(async () => {
    const outer = await canvas.boundingBox();
    if (!outer) throw new Error("no canvas");
    for (const node of await page.locator("[data-testid^=tree-node-]").all()) {
      const box = await node.boundingBox();
      if (!box) throw new Error("no node");
      expect(box.x).toBeGreaterThanOrEqual(outer.x);
      expect(box.x + box.width).toBeLessThanOrEqual(outer.x + outer.width);
      expect(box.y + box.height).toBeLessThanOrEqual(outer.y + outer.height);
    }
  }).toPass();
});

test("a drop-down opens, moves and chooses from the keyboard", async ({ page }) => {
  await open(page, "/");
  const metric = page.getByRole("combobox", { name: /^Metric/ });
  await metric.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("listbox")).toBeVisible();
  // Radix hides the page behind an open list from screen readers and keeps the focus in the list;
  // axe cannot see the second half, so only the list itself is checked here.
  await expectAccessible(page, "[role=listbox]");
  const focusInList = () =>
    page.evaluate(() => !!document.activeElement?.closest("[role=listbox]"));
  await page.keyboard.press("Tab");
  expect(await focusInList()).toBe(true);
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/metric_id=/);
  await expect(metric).toBeFocused();
  // The Quality page has two more, and no native select is left anywhere.
  for (const path of ["/quality", "/pit-audit", "/what-if", "/tree", "/methods"]) {
    await open(page, path);
    // Radix keeps a hidden one for forms; it is outside the accessibility tree.
    await expect(page.locator("select:not([aria-hidden=true])")).toHaveCount(0);
  }
});

test("a quality rule explains itself on hover and on keyboard focus", async ({ page }) => {
  await open(page, "/quality");
  const rules = page.getByRole("region", { name: "Data quality rules" });
  const [first, second] = [0, 1].map((i) => rules.getByRole("button", { name: /^R\d\d / }).nth(i));
  if (!first || !second) throw new Error("no rules");
  await first.hover();
  await expect(page.getByRole("tooltip")).toContainText("Risk");
  await page.mouse.move(2, 2, { steps: 5 });
  await expect(page.getByRole("tooltip")).toHaveCount(0);
  await second.focus();
  await expect(page.getByRole("tooltip")).toContainText("Action");
  await expectAccessible(page);
  await page.keyboard.press("Escape");
  await expect(page.getByRole("tooltip")).toHaveCount(0);
});

test("the largest drop opens in the whole tree with the effect of the headline", async ({
  page,
}) => {
  await open(page, "/");
  const summary = page.getByRole("region", { name: "Summary" });
  const jump = summary.getByRole("link", { name: /^Jump to Top Drop/ });
  test.skip((await jump.count()) === 0, "no segment fell in this data");
  const effect = (await summary.getByRole("button", { name: / effect/ }).innerText()).trim();
  await jump.click();
  const row = page.locator("tr[aria-current=true]");
  await expect(row).toBeInViewport();
  // The headline shows two decimals, the table none.
  const whole = /[\d,]+/.exec(effect)?.[0].slice(0, -1) ?? "?";
  await expect(row).toContainText(whole);
  await expectAccessible(page);
});

test("the nodes that Impact Mode leaves out stay readable", async ({ page }) => {
  await open(page, "/lineage?impact=1&node=gold_kpi_agg");
  const dimmed = page.locator('[data-testid^="lineage-node-"][data-state="dimmed"]');
  await expect(dimmed.first()).toBeVisible();
  // Measured here: axe gives no verdict on text above the drawing of the graph.
  const lowest = await dimmed.evaluateAll((nodes) => {
    const rgba = (text: string) => {
      const [r = 0, g = 0, b = 0, alpha = 1] = (text.match(/[\d.]+/g) ?? []).map(Number);
      return { rgb: [r, g, b], alpha };
    };
    const luminance = (rgb: number[]) => {
      const [r = 0, g = 0, b = 0] = rgb.map((c) =>
        c / 255 <= 0.04045 ? c / 255 / 12.92 : ((c / 255 + 0.055) / 1.055) ** 2.4,
      );
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const contrast = (el: Element) => {
      let opacity = 1;
      let behind = [255, 255, 255];
      let found = false;
      for (let up: Element | null = el; up; up = up.parentElement) {
        const style = getComputedStyle(up);
        opacity *= Number(style.opacity);
        const { rgb, alpha } = rgba(style.backgroundColor);
        if (!found && alpha === 1) [behind, found] = [rgb, true];
      }
      const ink = rgba(getComputedStyle(el).color).rgb;
      const seen = ink.map((c, i) => c * opacity + (behind[i] ?? 0) * (1 - opacity));
      const [dark = 0, light = 0] = [luminance(seen), luminance(behind)].sort((x, y) => x - y);
      return (light + 0.05) / (dark + 0.05);
    };
    return Math.min(
      ...nodes.flatMap((n) => [...n.querySelectorAll("span.truncate")].map(contrast)),
    );
  });
  expect(lowest).toBeGreaterThanOrEqual(4.5);
  await expectAccessible(page);
});

test("the profile can be switched on a narrow screen", async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 768 });
  await open(page, "/");
  await expectAccessible(page);
  await page.getByRole("combobox", { name: /^Profile/ }).click();
  await expect(page.getByRole("option").first()).toBeVisible();
  await page.keyboard.press("Escape");
  const wider = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(wider).toBeLessThanOrEqual(0);
});

test("a change driver filters the page, opens its explanation and leads to the simulator", async ({
  page,
}) => {
  const problems = watchConsole(page);
  await open(page, "/tree");
  const drivers = page.locator("section.panel").filter({ hasText: "What changed" });
  await drivers.locator("[data-num]").first().click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await expectAccessible(page, "[role=dialog]");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);

  const pick = drivers.getByRole("button", { name: /^Filter by / }).first();
  await pick.focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/filters=/);
  await expect(page.locator("[aria-busy=true]")).toHaveCount(0);
  await expect(page.getByTestId("residual")).toContainText("0.00");
  const filters = new URL(page.url()).searchParams.get("filters");
  await drivers.getByRole("link", { name: /Simulate/ }).click();
  await expect(page).toHaveURL(/\/what-if\?/);
  expect(new URL(page.url()).searchParams.get("filters")).toBe(filters);
  expect(problems).toEqual([]);
});
