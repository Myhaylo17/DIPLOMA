/** What unit tests cannot see: real layout, pointer events, canvas hits and focus. */
import { expect, test } from "@playwright/test";
import { expectAccessible, open } from "./helpers";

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

test("the tree and the waterfall highlight each other", async ({ page }) => {
  await open(page, "/tree");
  const lit = page.locator('[data-highlight="highlighted"]');
  const node = page.locator('[data-testid^="tree-node-"][data-testid*="."]').first();
  await node.hover();
  await expect(node).toHaveAttribute("data-highlight", "highlighted");
  await expect(page.getByRole("tooltip")).toContainText("Trust");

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
  await open(page, "/");
  await page.getByRole("link", { name: /^Jump to Top Drop/ }).click();
  await expect(page).toHaveURL(/\/tree\?.*filters=/);
  await expect(page.getByTestId("residual")).toHaveText("Residual: 0.00 ₴");
  await page.getByRole("link", { name: /Methods Lab/ }).click();
  await expect(page).toHaveURL(/\/methods\?.*filters=/);
});
