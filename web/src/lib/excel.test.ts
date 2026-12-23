import ExcelJS, { type Workbook } from "exceljs";
import { buildWorkbook, type Report, sheetTitle } from "./excel";
import { setCurrency } from "./format";

const report: Report = {
  title: "A table",
  sheetName: "Page: one/two",
  fileName: "x.xlsx",
  facts: [
    ["Report", "Page · Profile"],
    ["A rather long label", "None (all segments)"],
  ],
  columns: [
    { header: "Name", format: "text" },
    { header: "Month", format: "month" },
    { header: "Amount", format: "money" },
    { header: "Share", format: "share" },
    { header: "Rows", format: "count" },
    { header: "Precision", format: "scientific" },
  ],
  rows: [
    ["Київ ₴", "2025-12-01", 1234567890.12, 0.1234, 1500, 1.5e-16],
    ["=1+1", "2025-11-01", -2, null, 7, 0],
  ],
};

/** Written to a file and read back: what Excel gets, not what was meant. */
async function roundTrip(source: Report): Promise<Workbook> {
  const buffer = await (await buildWorkbook(source)).xlsx.writeBuffer();
  const book = new ExcelJS.Workbook();
  await book.xlsx.load(buffer);
  return book;
}

describe("Excel report", () => {
  it("starts with its origin, then a frozen, filtered header", async () => {
    const [sheet] = (await roundTrip(report)).worksheets;
    expect(sheet?.getCell("A1").value).toBe("A table");
    expect([sheet?.getCell("A3").value, sheet?.getCell("B3").value]).toEqual(report.facts[1]);
    // Two facts, one empty row, then the header in row 5.
    expect(sheet?.getRow(5).getCell(3).value).toBe("Amount");
    expect(sheet?.getRow(5).getCell(1).font.bold).toBe(true);
    expect(sheet?.views[0]).toMatchObject({ state: "frozen", ySplit: 5 });
    expect(sheet?.autoFilter).toBe("A5:F7");
  });

  it("writes numbers as numbers with the format of their unit, and months as dates", async () => {
    const [sheet] = (await roundTrip(report)).worksheets;
    const cell = (column: string) => sheet?.getCell(`${column}6`);
    expect(cell("A")?.value).toBe("Київ ₴");
    expect(cell("B")?.value).toEqual(new Date("2025-12-01T00:00:00Z"));
    expect(cell("C")).toMatchObject({ value: 1234567890.12, numFmt: '#,##0.00 "₴"' });
    expect(cell("D")).toMatchObject({ value: 0.1234, numFmt: "0.0%" });
    expect(cell("E")).toMatchObject({ value: 1500, numFmt: "#,##0" });
    expect(cell("F")?.numFmt).toBe("0.0E+00");
    expect(sheet?.getCell("D7").value).toBeNull();
    // Text stays text: a leading "=" must not become a formula.
    expect(sheet?.getCell("A7").type).toBe(ExcelJS.ValueType.String);
  });

  it("gives money the currency of the active profile", async () => {
    setCurrency("€");
    const [sheet] = (await roundTrip(report)).worksheets;
    expect(sheet?.getCell("C6").numFmt).toBe('#,##0.00 "€"');
  });

  it("makes every column wide enough for its header and its numbers", async () => {
    const [sheet] = (await roundTrip(report)).worksheets;
    expect(sheet?.getColumn(3).width).toBeGreaterThan("1,234,567,890.12 ₴".length);
    expect(sheet?.getColumn(1).width).toBeGreaterThan("A rather long label".length);
    report.columns.forEach(({ header }, i) => {
      expect(sheet?.getColumn(i + 1).width).toBeGreaterThan(header.length + 2);
    });
  });

  it("makes a sheet name Excel accepts", () => {
    expect(sheetTitle("Page: one/two")).toBe("Page one two");
    expect(sheetTitle("x".repeat(40))).toHaveLength(31);
    expect(sheetTitle("::")).toBe("Report");
  });
});
