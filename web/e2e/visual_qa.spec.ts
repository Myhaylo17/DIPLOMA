import { mkdirSync } from "node:fs";
import path from "node:path";
import { isDeepStrictEqual } from "node:util";
import { expect, type Locator, type Page, test } from "@playwright/test";
import {
  expectAccessible,
  expectNoSidewaysScroll,
  offerScenarios,
  open,
  watchConsole,
} from "./helpers";

/**
 * What a person would see at a glance and no unit test can: that nothing is cut off, no chart is
 * empty, nothing moves under the pointer, and no raw address is a title. It reads its expectations
 * from the page, so it holds on every tier of data.
 *
 * `PREVIEW=1` also writes what it saw to `.claude-tmp/screens-preview/`.
 */
const PREVIEW = process.env["PREVIEW"] === "1";
const PREVIEW_DIR = path.resolve(import.meta.dirname, "../../.claude-tmp/screens-preview");

const VIEWPORTS = [
  { width: 1440, height: 900 },
  { width: 1280, height: 800 },
  { width: 375, height: 812 },
];

const ROUTES = [
  "/",
  "/tree",
  "/what-if",
  "/scenarios",
  "/pit-audit",
  "/backtest",
  "/releases",
  "/quality",
  "/lineage",
  "/methods",
];

const NUMBER = "#main button[data-num]";
/** An address inside an answer, such as `elasticity.0.ci95_low` or `Backtest: profit.fx.price`. */
const ADDRESS = /\b[a-z][a-z0-9_]*\.[a-z0-9_.]+\b|\b[a-z]+_[a-z_]+\b/;

const nameOf = (route: string) => (route === "/" ? "overview" : route.slice(1));

async function preview(page: Page, name: string): Promise<void> {
  if (!PREVIEW) return;
  mkdirSync(PREVIEW_DIR, { recursive: true });
  await page.screenshot({ path: path.join(PREVIEW_DIR, `${name}.png`) });
}

/** Every chart on the page has a size, a drawing in it, and the drawing fits its box. */
async function expectChartsDrawn(page: Page): Promise<number> {
  const charts = page.locator("[data-chart]:visible");
  const count = await charts.count();
  for (let i = 0; i < count; i++) {
    const chart = charts.nth(i);
    const name = (await chart.getAttribute("aria-label")) ?? `chart ${i}`;
    // The drawing follows a new size a moment later.
    await expect
      .poll(
        () =>
          chart.evaluate((box) => {
            const svg = box.querySelector("svg");
            const [outer, inner] = [box.getBoundingClientRect(), svg?.getBoundingClientRect()];
            if (!svg || !inner) return "no drawing";
            if (outer.width <= 0 || outer.height <= 0) return "no size";
            if (inner.width <= 0 || inner.height <= 0) return "empty drawing";
            if (inner.width > outer.width + 1 || inner.height > outer.height + 1) return "cut off";
            return svg.querySelectorAll("path, text").length > 1 ? "drawn" : "nothing drawn";
          }),
        { message: name },
      )
      .toBe("drawn");
  }
  return count;
}

for (const viewport of VIEWPORTS) {
  const size = `${viewport.width}×${viewport.height}`;
  test.describe(size, () => {
    test.use({ viewport });

    for (const route of ROUTES) {
      test(`${route} fits, draws its charts and is accessible`, async ({ page }) => {
        const problems = watchConsole(page);
        if (route === "/scenarios") await offerScenarios(page);
        await open(page, route);
        await expectNoSidewaysScroll(page);
        await expectChartsDrawn(page);
        await expectAccessible(page);
        await preview(page, `${nameOf(route)}-${viewport.width}`);
        expect(problems).toEqual([]);
      });
    }
  });
}

test("the pages that are about a picture have one", async ({ page }) => {
  for (const route of ["/", "/tree", "/what-if", "/backtest", "/pit-audit"]) {
    await open(page, route);
    expect(await expectChartsDrawn(page), route).toBeGreaterThan(0);
  }
});

for (const route of ROUTES) {
  test(`${route}: the open Explain drawer has a title in words and is accessible`, async ({
    page,
  }) => {
    const problems = watchConsole(page);
    if (route === "/scenarios") await offerScenarios(page);
    await open(page, route);
    const numbers = page.locator(NUMBER);
    // Only the graph of the tables and the stored experiments show no number of the database.
    if ((await numbers.count()) === 0) {
      expect(["/lineage", "/methods", "/releases"]).toContain(route);
      return;
    }
    // The first, one from the middle and the last: headline, chart cards, table.
    const count = await numbers.count();
    for (const at of new Set([0, Math.floor(count / 2), count - 1])) {
      const number = numbers.nth(at);
      if (!(await number.isVisible())) continue;
      await number.click();
      const drawer = await explained(page);
      if (at === 0) {
        await expectAccessible(page);
        await drawer.getByText("Technical proof").click();
        await expect(drawer.getByRole("heading", { name: "Mathematical formula" })).toBeVisible();
        await expectAccessible(page);
        await preview(page, `drawer-${nameOf(route)}`);
      }
      await page.keyboard.press("Escape");
      await expect(drawer).toBeHidden();
    }
    expect(problems).toEqual([]);
  });
}

/** The drawer with its answer in it and a title a person can read. */
async function explained(page: Page): Promise<Locator> {
  const drawer = page.getByTestId("explain-drawer");
  await expect(drawer).toBeVisible();
  await expect(drawer.getByRole("status", { name: "Loading" })).toHaveCount(0);
  await expect(drawer.getByRole("alert")).toHaveCount(0);
  const title = (await drawer.getByRole("heading", { level: 2 }).textContent()) ?? "";
  expect(title).not.toBe("");
  // Tables of the warehouse are called by their names on every page.
  expect(title.replace(/^Table \w+/, "Table")).not.toMatch(ADDRESS);
  return drawer;
}

interface Watch {
  hidden: number;
  rebuilt: number;
  moved: number;
}

/**
 * Counts, from now on, what a flicker is made of: nodes that are hidden, elements added or removed
 * inside the tree, and nodes whose place or size is written again. A bounding box alone missed the
 * defect: the nodes came back to the same place, one frame later.
 */
const watchTree = (page: Page) =>
  page.getByTestId("kpi-tree").evaluate((tree) => {
    const seen: Watch = { hidden: 0, rebuilt: 0, moved: 0 };
    (globalThis as unknown as { seen: Watch }).seen = seen;
    new MutationObserver((records) => {
      for (const { type, target, addedNodes, removedNodes } of records) {
        if (type === "childList") seen.rebuilt += addedNodes.length + removedNodes.length;
        else if (target instanceof HTMLElement && target.matches(".react-flow__node")) {
          seen.moved += 1;
          if (target.style.visibility === "hidden") seen.hidden += 1;
        }
      }
    }).observe(tree, {
      subtree: true,
      childList: true,
      attributes: true,
      attributeFilter: ["style"],
    });
  });

const seenByWatch = (page: Page) =>
  page.evaluate(() => ({ ...(globalThis as unknown as { seen: Watch }).seen }));

for (const viewport of VIEWPORTS) {
  for (const url of ["/tree", "/tree?metric_id=profit"]) {
    test(`the tree of ${url} does not move or flicker at ${viewport.width} px`, async ({
      page,
    }) => {
      await page.setViewportSize(viewport);
      const problems = watchConsole(page);
      await open(page, url);
      const nodes = page.locator("[data-testid^=tree-node-]");
      await expect(nodes.first()).toBeVisible();
      const count = await nodes.count();
      expect(count).toBeGreaterThan(1);

      let visited = 0;
      for (let i = 0; i < count; i++) {
        const node = nodes.nth(i);
        await page.mouse.move(1, 1);
        await node.evaluate((el) => {
          el.scrollIntoView({ block: "center" });
        });
        // The tooltip and the highlight of the last node are gone, and the scroll has ended.
        await expect(page.locator("[data-highlight=highlighted]")).toHaveCount(0);
        const box = async () => {
          const b = await node.boundingBox();
          if (!b) throw new Error("the node is not drawn");
          return b;
        };
        // The tree is fitted to its canvas once after it is drawn; that is not the pointer's doing.
        await expect
          .poll(async () => {
            const first = await box();
            await page.waitForTimeout(150);
            return isDeepStrictEqual(first, await box());
          })
          .toBe(true);
        const before = await box();
        const canvas = await page.getByTestId("kpi-tree").boundingBox();
        // On a narrow screen a part of the tree is outside its canvas until it is panned there.
        const at = { x: before.x + before.width / 2, y: before.y + before.height / 2 };
        if (!canvas || at.x < canvas.x || at.x > canvas.x + canvas.width) continue;
        visited += 1;

        await watchTree(page);
        for (const step of [0.2, 0.35, 0.5, 0.65, 0.8]) {
          await page.mouse.move(before.x + before.width * step, at.y);
          const now = await box();
          const id = await node.getAttribute("data-testid");
          expect(
            {
              dx: now.x - before.x,
              dy: now.y - before.y,
              dw: now.width - before.width,
              dh: now.height - before.height,
            },
            id ?? "",
          ).toEqual({ dx: 0, dy: 0, dw: 0, dh: 0 });
        }
        // Long enough for the tooltip to open: it must not take the pointer from the node either.
        await page.waitForTimeout(400);
        expect(await box()).toEqual(before);
        expect(await node.evaluate((el) => el.matches(":hover"))).toBe(true);
        expect(await seenByWatch(page)).toEqual({ hidden: 0, rebuilt: 0, moved: 0 });
      }
      expect(visited).toBeGreaterThan(0);
      expect(problems).toEqual([]);
    });
  }
}

interface Box {
  x: number;
  y: number;
  width: number;
  height: number;
}

/** Whether two boxes share more than an edge; half a pixel is rounding. */
const overlap = (a: Box, b: Box): boolean =>
  Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x) > 0.5 &&
  Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y) > 0.5;

const inside = (a: Box, b: Box): boolean =>
  a.x >= b.x - 0.5 &&
  a.y >= b.y - 0.5 &&
  a.x + a.width <= b.x + b.width + 0.5 &&
  a.y + a.height <= b.y + b.height + 0.5;

async function boxOf(locator: Locator): Promise<Box> {
  const box = await locator.boundingBox();
  if (!box) throw new Error("the element is not drawn");
  return box;
}

for (const viewport of VIEWPORTS.filter((v) => v.width >= 1280)) {
  for (const amount of ["the two largest amounts", "every rule"] as const) {
    test(`the badges of the blast radius of ${amount} are whole at ${viewport.width} px`, async ({
      page,
    }) => {
      const problems = watchConsole(page);
      const answer = await page.request.get("/api/v1/lineage/blast-radius");
      const { rules } = (await answer.json()) as {
        rules: { code: string; phantom: { value: number } | null }[];
      };
      const size = (r: (typeof rules)[number]) => r.phantom?.value ?? 0;
      const largest = [...rules].sort((a, b) => size(b) - size(a));
      expect(size(largest[0] ?? { code: "", phantom: null })).toBeGreaterThan(0);
      const on = amount === "every rule" ? rules : largest.slice(0, 2);

      await page.setViewportSize(viewport);
      await open(page, `/lineage?rules=${on.map((r) => r.code).join(",")}`);
      const graph = page.getByTestId("lineage-graph");
      const badges = graph.locator("[data-testid^=lineage-badge-]");
      await expect(badges.filter({ hasText: "phantom" }).first()).toBeVisible();
      // The graph is fitted to its canvas a moment after the answer has arrived.
      await expect
        .poll(async () => {
          const before = await boxOf(badges.first());
          await page.waitForTimeout(150);
          return isDeepStrictEqual(before, await boxOf(badges.first()));
        })
        .toBe(true);

      const canvas = await boxOf(graph);
      const nodes: { id: string | null; box: Box }[] = [];
      for (const node of await graph.locator("[data-node]").all()) {
        nodes.push({ id: await node.getAttribute("data-node"), box: await boxOf(node) });
      }
      for (const badge of await badges.all()) {
        const text = (await badge.textContent()) ?? "";
        const cut = await badge.evaluate((el) =>
          [el, ...el.children]
            .filter((line) => line.scrollWidth > line.clientWidth)
            .map((line) => line.textContent),
        );
        expect(cut, `cut off: ${text}`).toEqual([]);
        const box = await boxOf(badge);
        const own = `${(await badge.getAttribute("data-testid"))?.replace("lineage-badge-", "")}`;
        const [home] = nodes.filter((n) => n.id === own);
        if (!home) throw new Error(`no node for the badge ${own}`);
        expect(inside(box, home.box), `${own}: "${text}" stays in its node`).toBe(true);
        expect(inside(box, canvas), `${own}: "${text}" stays in the canvas`).toBe(true);
        const hit = nodes.filter((n) => n.id !== own && overlap(box, n.box)).map((n) => n.id);
        expect(hit, `${own}: "${text}" covers another node`).toEqual([]);
      }
      await expectAccessible(page);
      await graph.scrollIntoViewIfNeeded();
      await preview(page, `blast-${on.length}-${viewport.width}`);
      expect(problems).toEqual([]);
    });
  }
}

test("a click on a node of the KPI tree explains it in words", async ({ page }) => {
  await open(page, "/tree");
  const nodes = page.locator("[data-testid^=tree-node-]");
  await expect(nodes.first()).toBeVisible();
  for (let i = 0; i < (await nodes.count()); i++) {
    const node = nodes.nth(i);
    await node.scrollIntoViewIfNeeded();
    // The heading of the card, not one of its numbers: the whole card answers a click.
    await node.click({ position: { x: 12, y: 8 } });
    const drawer = await explained(page);
    await page.keyboard.press("Escape");
    await expect(drawer).toBeHidden();
  }
});

test("the tree and the waterfall mark the same factor, from either side", async ({ page }) => {
  await open(page, "/tree");
  const marked = page.locator("[data-highlight=highlighted]");
  const waterfall = page.locator("[data-chart][aria-label^='Waterfall']");
  // The factors come first; the last node is the total, which no bar stands for.
  const node = page.locator("[data-testid^=tree-node-]").first();
  await node.scrollIntoViewIfNeeded();
  await node.hover();
  await expect(marked).not.toHaveCount(0);
  await page.mouse.move(1, 1);
  await expect(marked).toHaveCount(0);

  await waterfall.scrollIntoViewIfNeeded();
  const box = await waterfall.boundingBox();
  if (!box) throw new Error("no waterfall");
  // Where the bars stand depends on the data, so the pointer looks for one.
  let found = false;
  for (let x = 0.15; x < 0.95 && !found; x += 0.04) {
    for (let y = 0.1; y < 0.85 && !found; y += 0.05) {
      await page.mouse.move(box.x + box.width * x, box.y + box.height * y);
      found = (await marked.count()) > 0;
    }
  }
  expect(found).toBe(true);
});
