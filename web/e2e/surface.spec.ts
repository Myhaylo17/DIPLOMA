/**
 * The safe operating zone on `/what-if` (ADR-0022, F2). It reads what the API answers and compares
 * the page with that, so it holds on every tier and every profile with the simulator.
 */
import { expect, type Locator, type Page, test } from "@playwright/test";
import { expectAccessible, open, watchConsole } from "./helpers";

const PATH = "/what-if";
const SECOND_PROFILE = "hotel_bookings";

interface Axis {
  lever: string;
  key: string;
  values: { value: number }[];
}
interface Surface {
  x: Axis;
  y: Axis;
  cells: unknown[];
}
interface Simulated {
  levers?: Record<string, Record<string, number>>;
}

const zone = (page: Page): Locator =>
  page
    .locator("section")
    .filter({ has: page.getByRole("heading", { name: "Safe Operating Zone", exact: true }) });

const mapOf = (page: Page): Locator => zone(page).locator("[data-chart][aria-label^='Change in']");

/** The answer of the map that the page asks for next, from the page's own request. */
const nextSurface = async (page: Page, act: () => Promise<void>): Promise<Surface> => {
  const [response] = await Promise.all([
    page.waitForResponse((r) => r.url().includes("/api/v1/whatif/surface") && r.ok()),
    act(),
  ]);
  return (await response.json()) as Surface;
};

const openMap = async (page: Page, url = PATH): Promise<Surface> => {
  const [surface] = await Promise.all([
    page.waitForResponse((r) => r.url().includes("/api/v1/whatif/surface") && r.ok()),
    open(page, url),
  ]);
  await expect(mapOf(page)).toBeVisible();
  await expect(page.locator("[aria-busy=true]")).toHaveCount(0);
  return (await surface.json()) as Surface;
};

const leversOf = (page: Page): Record<string, Record<string, number>> =>
  JSON.parse(new URL(page.url()).searchParams.get("levers") ?? "{}") as Record<
    string,
    Record<string, number>
  >;

/** The simulation that the page runs for these two lever values, after the debounce. */
const simulationFor = (page: Page, surface: Surface, vx: number, vy: number) =>
  page.waitForResponse((r) => {
    if (!r.url().includes("/api/v1/whatif/simulate") || !r.ok()) return false;
    const levers = (JSON.parse(r.request().postData() ?? "{}") as Simulated).levers ?? {};
    return (
      levers[surface.x.lever]?.[surface.x.key] === vx &&
      levers[surface.y.lever]?.[surface.y.key] === vy
    );
  });

const showTable = async (page: Page): Promise<void> => {
  await zone(page)
    .getByRole("button", { name: /^Show as table/ })
    .click();
  await expect(zone(page).getByRole("table")).toBeVisible();
};

test("the map is accessible, has its legend and a table with the same cells", async ({ page }) => {
  const problems = watchConsole(page);
  const surface = await openMap(page);
  const legend = zone(page).getByRole("list", { name: "Legend" });
  await expect(legend).toContainText("Break-even");
  await expect(legend).toContainText("not claimed safe");
  await expect(zone(page).getByRole("status")).toBeAttached();
  await showTable(page);
  await expect(zone(page).getByRole("button", { name: /^Set levers/ })).toHaveCount(
    surface.cells.length,
  );
  await expectAccessible(page);
  expect(problems).toEqual([]);
});

test("a changed axis goes into the link and asks for another map", async ({ page }) => {
  await openMap(page);
  const horizontal = zone(page).getByRole("combobox", { name: /^Horizontal/ });
  const vertical = zone(page).getByRole("combobox", { name: /^Vertical/ });
  const now = [await horizontal.innerText(), await vertical.innerText()];
  await horizontal.click();
  const options = page.getByRole("option");
  const names = (await options.allInnerTexts()).map((t) => t.trim());
  const target = names.find((n) => !now.some((t) => t.includes(n)));
  if (!target) throw new Error("the profile offers no third lever value");
  const next = await nextSurface(page, () => options.filter({ hasText: target }).first().click());
  await expect(page).toHaveURL(/map_x=/);
  await expect(mapOf(page)).toHaveAttribute("aria-label", new RegExp(target));
  expect(next.x.lever).not.toBe("");
  // The link alone brings the same pair back.
  const link = page.url();
  await openMap(page, link);
  await expect(mapOf(page)).toHaveAttribute("aria-label", new RegExp(target));
});

test("a cell chosen through the table by keyboard sets both sliders and runs the simulation", async ({
  page,
}) => {
  const surface = await openMap(page);
  await showTable(page);
  const nx = surface.x.values.length;
  const k = Math.min(surface.cells.length - 1, 2 * nx + 3);
  const [ix, iy] = [k % nx, Math.floor(k / nx)];
  const [vx, vy] = [surface.x.values[ix]?.value ?? NaN, surface.y.values[iy]?.value ?? NaN];
  const button = zone(page)
    .getByRole("button", { name: /^Set levers/ })
    .nth(k);
  await button.focus();
  const simulated = simulationFor(page, surface, vx, vy);
  await page.keyboard.press("Enter");
  await expect(zone(page).getByText(/Monte Carlo runs for this point/)).toBeVisible();
  await expect.poll(() => leversOf(page)[surface.x.lever]?.[surface.x.key]).toBe(vx);
  expect(leversOf(page)[surface.y.lever]?.[surface.y.key]).toBe(vy);
  await simulated;
  await expect(page.getByText("No levers moved.")).toBeHidden();
  // The sliders show the point, and the map is not asked again for it.
  const sliders = await page
    .getByRole("slider")
    .evaluateAll((all) => all.map((s) => Number((s as HTMLInputElement).value)));
  expect(sliders.some((v) => Math.abs(v - vx) < 0.005)).toBe(true);
  expect(sliders.some((v) => Math.abs(v - vy) < 0.005)).toBe(true);

  // The link survives a reload and still holds the point.
  const link = page.url();
  await openMap(page, link);
  expect(leversOf(page)[surface.x.lever]?.[surface.x.key]).toBe(vx);
  expect(leversOf(page)[surface.y.lever]?.[surface.y.key]).toBe(vy);
  await expect(page.getByText("No levers moved.")).toBeHidden();
});

test("a click on a cell of the chart does the same", async ({ page }) => {
  const surface = await openMap(page);
  await mapOf(page).scrollIntoViewIfNeeded();
  const box = await mapOf(page).boundingBox();
  if (!box) throw new Error("no map");
  const [nx, ny] = [surface.x.values.length, surface.y.values.length];
  const [ix, iy] = [Math.min(2, nx - 1), Math.min(3, ny - 1)];
  const [vx, vy] = [surface.x.values[ix]?.value ?? NaN, surface.y.values[iy]?.value ?? NaN];
  // The plot area keeps 84 px on the left, 12 on the right, 8 above and 56 below (surface.ts);
  // the first row is at the bottom.
  const [w, h] = [(box.width - 96) / nx, (box.height - 64) / ny];
  const simulated = simulationFor(page, surface, vx, vy);
  await page.mouse.click(box.x + 84 + (ix + 0.5) * w, box.y + box.height - 56 - (iy + 0.5) * h);
  await expect.poll(() => leversOf(page)[surface.x.lever]?.[surface.x.key]).toBe(vx);
  expect(leversOf(page)[surface.y.lever]?.[surface.y.key]).toBe(vy);
  await simulated;
  await expect(zone(page).getByText(/Monte Carlo runs for this point/)).toBeVisible();
});

test("a number of the table opens the Explain drawer and gives focus back", async ({ page }) => {
  await openMap(page);
  await showTable(page);
  const number = zone(page)
    .getByRole("button", { name: /Explain this number/ })
    .first();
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

test("the page does not scroll sideways at 1280 px", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await openMap(page);
  await showTable(page);
  const wider = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(wider).toBeLessThanOrEqual(0);
});

test("a profile without the simulator gets the closed page and never asks for a map", async ({
  page,
}) => {
  const known = await page.request.get(`/api/v1/meta/schema?profile=${SECOND_PROFILE}`);
  test.skip(!known.ok(), "this database has no second profile");
  const meta = (await known.json()) as {
    capabilities: { whatif: boolean; whatif_note: string | null };
  };
  test.skip(meta.capabilities.whatif, "the second profile has a simulator");
  const asked: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("/api/v1/whatif/surface")) asked.push(r.url());
  });
  const problems = watchConsole(page);
  await open(page, `${PATH}?profile=${SECOND_PROFILE}`);
  await expect(page.getByRole("region", { name: "Not available" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Safe Operating Zone" })).toHaveCount(0);
  await expectAccessible(page);
  expect(asked).toEqual([]);
  expect(problems.filter((p) => !p.includes("422"))).toEqual([]);
});
