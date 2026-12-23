import ExcelJS from "exceljs";
import { expect, test } from "@playwright/test";
import { open } from "./helpers";

const PAGES = ["/", "/tree", "/what-if", "/pit-audit", "/quality", "/methods"];

for (const path of PAGES) {
  test(`every table of ${path} downloads as a formatted workbook`, async ({ page }, info) => {
    const scripts: string[] = [];
    page.on("request", (r) => scripts.push(r.url()));
    await open(page, path);
    expect(scripts.filter((url) => /exceljs/.test(url))).toEqual([]);

    const buttons = page.getByRole("button", { name: /Export Excel/ });
    const count = await buttons.count();
    expect(count).toBeGreaterThan(0);
    for (let i = 0; i < count; i++) {
      const [file] = await Promise.all([page.waitForEvent("download"), buttons.nth(i).click()]);
      expect(file.suggestedFilename()).toMatch(/^[a-z0-9-]+_[a-z0-9-]+_\d{4}-\d\d-\d\d\.xlsx$/);
      const target = info.outputPath(`${i}.xlsx`);
      await file.saveAs(target);

      const book = new ExcelJS.Workbook();
      await book.xlsx.readFile(target);
      const [sheet] = book.worksheets;
      if (!sheet) throw new Error("no sheet");
      const view = sheet.views[0];
      const header = view?.state === "frozen" ? (view.ySplit ?? 0) : 0;
      expect(header).toBeGreaterThan(3);
      expect(sheet.autoFilter).toBeTruthy();
      expect(sheet.getRow(header).getCell(1).font.bold).toBe(true);
      expect(sheet.rowCount).toBeGreaterThan(header);
      const facts = Array.from({ length: header - 2 }, (_, r) => sheet.getCell(r + 2, 1).value);
      expect(facts).toContain("Exported");

      sheet.getRow(header + 1).eachCell((cell) => {
        // A number is a number, never text such as "1,234 ₴".
        if (typeof cell.value === "string") expect(cell.value).not.toMatch(/^[\d\s,.]+ ?[₴%]?$/);
      });
    }
  });
}
