import { mkdirSync } from "node:fs";
import path from "node:path";
import { expect, type Page, test } from "@playwright/test";
import { expectAccessible, offerScenarios, open, watchConsole } from "./helpers";

/** `SCREENS=1` refreshes the screenshots of the documentation (make screens). */
const SCREENS = process.env["SCREENS"] === "1";
const SCREENS_DIR = path.resolve(import.meta.dirname, "../../docs/screens");

interface Screen {
  name: string;
  url: string;
  /** What must be in place before the page is opened. */
  prepare?: (page: Page) => Promise<void>;
  /** What the page is for: if this is missing, the page has failed whatever else renders. */
  proves: (page: Page) => Promise<void>;
  /** Brings the page into a telling state for the documentation screenshot. */
  stage?: (page: Page) => Promise<void>;
}

const SCREEN_LIST: Screen[] = [
  {
    name: "1-overview",
    url: "/",
    proves: async (page) => {
      await expect(page.getByRole("img", { name: /per week for both periods/ })).toBeVisible();
      await expect(page.getByRole("link", { name: "See all change drivers" })).toBeVisible();
    },
  },
  {
    name: "2-kpi-tree",
    url: "/tree",
    proves: async (page) => {
      await expect(page.getByTestId("residual")).toHaveText("Residual: 0.00 ₴");
      await expect(page.getByTestId("kpi-tree")).toBeVisible();
      await expect(page.locator("[data-testid^=tree-node-]").first()).toBeVisible();
      await expect(page.getByRole("heading", { name: "What changed" })).toBeVisible();
      await expect(page.getByRole("button", { name: /^Filter by / }).first()).toBeVisible();
    },
  },
  {
    name: "2b-factor-bridge",
    url: "/tree?view=bridge",
    proves: async (page) => {
      await expect(page.getByRole("img", { name: /factor effects per month/ })).toBeVisible();
      await expect(page.getByTestId("bridge-residual")).toContainText("0.00 ₴");
      await expect(page.getByRole("heading", { name: "Sum over the range" })).toBeVisible();
    },
  },
  {
    name: "2c-concentration",
    url: "/tree?view=concentration",
    proves: async (page) => {
      await expect(page.locator("[data-chart]").first()).toBeVisible();
      await expect(page.getByText(/^(Localized|Systemic)$/).first()).toBeVisible();
    },
  },
  {
    name: "3-what-if",
    url: "/what-if",
    proves: async (page) => {
      await expect(page.getByRole("heading", { name: "Forecast Fan Chart" })).toBeVisible();
      await expect(page.getByRole("slider").first()).toBeEnabled();
    },
    stage: async (page) => {
      await page.getByRole("spinbutton").nth(3).fill("18");
      await expect(page.getByText(/Extrapolation: outside/)).toBeVisible();
      await expect(page.locator("[aria-busy=true]")).toHaveCount(0);
    },
  },
  {
    name: "3b-decision-robustness",
    url: `/what-if?levers=${encodeURIComponent('{"price":{"COMP":0.1,"ECON":0.1,"PREM":0.1,"SUV":0.1,"VAN":0.1}}')}`,
    proves: async (page) => {
      const panel = page.locator(".panel", {
        has: page.getByRole("heading", { name: "Does the rate change hold up?" }),
      });
      // The verdicts depend on the data; the sentence and the five rates do not.
      await expect(panel.getByRole("heading", { level: 3 })).toHaveCount(5);
      await expect(
        panel.getByText(/pays off only while the elasticity stays/).first(),
      ).toBeVisible();
    },
  },
  {
    name: "4-pit-audit",
    url: "/pit-audit",
    proves: async (page) => {
      const verdict = page.getByRole("region", { name: "Verdict" });
      await expect(verdict.getByText("SCD2 PIT (Truth)")).toBeVisible();
      await expect(page.getByRole("img", { name: /^Versions of/ })).toBeVisible();
    },
  },
  {
    name: "4b-pit-audit-costs",
    url: "/pit-audit?audit_id=costs",
    proves: async (page) => {
      const verdict = page.getByRole("region", { name: "Verdict" });
      await expect(verdict.getByRole("heading")).toContainText("cost rules");
      await expect(page.getByRole("table", { name: /cost component/ })).toBeVisible();
      await expect(page.getByRole("img", { name: /^Versions of/ })).toBeVisible();
    },
  },
  {
    name: "4c-pit-audit-fleet",
    url: "/pit-audit?audit_id=fleet",
    proves: async (page) => {
      const verdict = page.getByRole("region", { name: "Verdict" });
      await expect(verdict.getByRole("heading")).toContainText("between segments");
      await expect(page.getByRole("heading", { name: "What moved" })).toBeVisible();
      await expect(page.getByRole("img", { name: /^Naive minus PIT by/ })).toBeVisible();
    },
  },
  {
    name: "5-data-quality",
    url: "/quality",
    proves: async (page) => {
      await expect(page.getByText("no row was lost")).toBeVisible();
      await expect(page.getByRole("region", { name: "Quarantined rows" })).toBeVisible();
    },
  },
  {
    name: "6-methods-lab",
    url: "/methods",
    proves: async (page) => {
      await expect(page.getByText("✓ exact").first()).toBeVisible();
      await expect(page.getByRole("heading", { name: "All experiments" })).toBeVisible();
    },
  },
  {
    name: "7-scenario-comparison",
    url: "/scenarios",
    prepare: offerScenarios,
    proves: async (page) => {
      await expect(page.getByText(/^Baseline vs A vs B/)).toBeVisible();
      await expect(page.getByRole("img", { name: /5th percentile/ })).toBeVisible();
      await expect(page.getByRole("table", { name: /Levers and risks/ })).toBeVisible();
    },
  },
  {
    name: "8-data-lineage",
    url: "/lineage",
    proves: async (page) => {
      const graph = page.getByTestId("lineage-graph");
      await expect(graph.locator("[data-testid^=lineage-node-]").first()).toBeVisible();
      // A real click on a node: the canvas must not swallow it.
      await graph.locator("[data-state]").first().click();
      await expect(page.getByRole("table", { name: /^Columns of/ })).toBeVisible();
    },
    stage: async (page) => {
      await page.getByRole("switch", { name: "Impact Mode" }).click();
      await page.getByTestId("lineage-node-silver_bookings").click();
      await expect(page.getByTestId("lineage-node-gold_kpi_daily")).toHaveAttribute(
        "data-state",
        "impacted",
      );
      await expect(page.getByRole("table", { name: "Columns of silver_bookings" })).toBeVisible();
    },
  },
  {
    name: "8b-blast-radius",
    url: "/lineage?rules=R01,R03",
    proves: async (page) => {
      await expect(page.getByTestId("lineage-node-dq_gate")).toContainText("2 rules off");
      await expect(page.getByTestId("blast-summary")).toContainText("Phantom amount on");
    },
  },
  {
    name: "9-scenario-backtest",
    url: "/backtest",
    proves: async (page) => {
      await expect(page.getByRole("heading", { name: "Predicted vs Actual" })).toBeVisible();
      await expect(page.getByRole("heading", { name: "Error Attribution" })).toBeVisible();
    },
  },
];

for (const screen of SCREEN_LIST) {
  test(`${screen.name} renders, is accessible and keeps the console clean`, async ({ page }) => {
    const problems = watchConsole(page);
    await screen.prepare?.(page);
    await open(page, screen.url);
    await screen.proves(page);
    await expectAccessible(page);
    if (SCREENS) {
      await screen.stage?.(page);
      mkdirSync(SCREENS_DIR, { recursive: true });
      // Not `fullPage`: it resizes the page while it captures, and charts are caught half-way.
      const height = await page.evaluate(() => document.documentElement.scrollHeight);
      await page.setViewportSize({ width: 1440, height });
      await page.waitForTimeout(300);
      await page.screenshot({ path: path.join(SCREENS_DIR, `${screen.name}.png`) });
    }
    // The narrowest screen we promise (KB §6.5): nothing may push the page sideways.
    await page.setViewportSize({ width: 1280, height: 800 });
    const overflow = () =>
      page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    await expect.poll(overflow).toBeLessThanOrEqual(0);
    expect(problems).toEqual([]);
  });
}
