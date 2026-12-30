/** A printed page has no filter bar: its head must say what the figures are about. */
import { expect, test } from "@playwright/test";
import { expectAccessible, open } from "./helpers";

interface Schema {
  profile: { label: string; data_label: string };
  dimensions: { id: string; label: string; values: string[] }[];
}

test("the head of a printed page names the data set, the period and the filters", async ({
  page,
}) => {
  const meta = (await (await page.request.get("/api/v1/meta/schema")).json()) as Schema;
  const [dimension] = meta.dimensions;
  if (!dimension) throw new Error("a data set without dimensions");
  const value = dimension.values[0] ?? "";
  const filters = `filters=${encodeURIComponent(JSON.stringify({ [dimension.id]: [value] }))}`;
  const head = page.getByTestId("print-scope");

  await open(page, `/tree?${filters}`);
  await expect(head).toBeHidden();
  await expect(page.getByRole("region", { name: "Filters" })).toBeVisible();

  await page.emulateMedia({ media: "print" });
  await expect(page.getByRole("region", { name: "Filters" })).toBeHidden();
  await expect(head).toBeVisible();
  await expect(head).toContainText(`${meta.profile.label} · ${meta.profile.data_label}`);
  await expect(head).toContainText(/P0 .+ → P1 .+/);
  await expect(head).toContainText(dimension.label);
  await expect(head).toContainText(value);
  await expectAccessible(page);

  // A page without a period names the dates that its data cover.
  await page.emulateMedia({ media: "screen" });
  await open(page, "/quality");
  await page.emulateMedia({ media: "print" });
  await expect(head).toContainText(/Data from.+\d{4} – .+\d{4}/);
});
