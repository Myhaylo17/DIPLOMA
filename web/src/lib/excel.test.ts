import ExcelJS, { type Workbook } from "exceljs";
import { buildWorkbook, buildWorkbookOf, type Report, sheetNames, sheetTitle } from "./excel";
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

describe("workbook of several sheets", () => {
  const second: Report = {
    ...report,
    title: "Second",
    sheetName: "Page: one/two",
    facts: [["Report", "Other"]],
    columns: [
      { header: "Name", format: "text" },
      { header: "Value", format: "number" },
    ],
    rows: [
      ["share", { value: 0.25, format: "share" }],
      ["money", { value: 12.5, format: "money" }],
      ["empty", { value: null, format: "count" }],
    ],
    more: [
      {
        heading: "Below",
        columns: [
          { header: "Kind", format: "text" },
          { header: "Residual", format: "scientific" },
        ],
        rows: [["check", 1.5e-16]],
      },
    ],
  };

  async function load(sheets: Report[]): Promise<Workbook> {
    const buffer = await (await buildWorkbookOf("Both", sheets)).xlsx.writeBuffer();
    const book = new ExcelJS.Workbook();
    await book.xlsx.load(buffer);
    return book;
  }

  it("writes every sheet as a single export would, under names that do not clash", async () => {
    const book = await load([report, second]);
    expect(book.worksheets.map((w) => w.name)).toEqual(["Page one two", "Page one two (2)"]);
    const [single] = (await roundTrip(report)).worksheets;
    const [first] = book.worksheets;
    expect(first?.getCell("A1").value).toBe(single?.getCell("A1").value);
    expect(first?.getCell("C6")).toMatchObject({ value: 1234567890.12, numFmt: '#,##0.00 "₴"' });
    expect(first?.autoFilter).toBe(single?.autoFilter);
  });

  it("gives a cell the format of its own where the column has another", async () => {
    const sheet = (await load([second])).worksheets[0];
    // One fact, one empty row, header in row 4.
    expect(sheet?.getCell("B5")).toMatchObject({ value: 0.25, numFmt: "0.0%" });
    expect(sheet?.getCell("B6")).toMatchObject({ value: 12.5, numFmt: '#,##0.00 "₴"' });
    expect(sheet?.getCell("B7").value).toBeNull();
    expect(sheet?.getCell("B7").numFmt).toBe("#,##0");
  });

  it("puts a second table under the first, with its own header, and filters only the first", async () => {
    const sheet = (await load([second])).worksheets[0];
    expect(sheet?.autoFilter).toBe("A4:B7");
    expect(sheet?.getCell("A9").value).toBe("Below");
    expect(sheet?.getCell("A10").value).toBe("Kind");
    expect(sheet?.getCell("B10").font.bold).toBe(true);
    expect(sheet?.getCell("B11")).toMatchObject({ value: 1.5e-16, numFmt: "0.0E+00" });
    expect(sheet?.views[0]).toMatchObject({ state: "frozen", ySplit: 4 });
  });

  it("keeps the names legal and unique, whatever the case and the length", () => {
    expect(sheetNames(["Summary", "summary", "SUMMARY"])).toEqual([
      "Summary",
      "summary (2)",
      "SUMMARY (3)",
    ]);
    const long = "x".repeat(31);
    const names = sheetNames([long, long, `${long}y`]);
    expect(names).toEqual([long, `${"x".repeat(27)} (2)`, `${"x".repeat(27)} (3)`]);
    expect(names.every((n) => n.length <= 31)).toBe(true);
    expect(sheetNames(["a/b", "a:b", "'quoted'"])).toEqual(["a b", "a b (2)", "quoted"]);
    expect(sheetNames(["::", "[]"])).toEqual(["Report", "Report (2)"]);
  });
});
