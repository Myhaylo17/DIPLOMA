/**
 * Turns a table into a formatted Excel report. ExcelJS is large, so it is loaded only when a report
 * is built, never with the page.
 */
import type { Style, Workbook } from "exceljs";
import { byUnit, currencySymbol, month, scientific } from "./format";

export type Cell = string | number | boolean | null | undefined;

/** Units of the API plus the kinds of cells only a table has. */
export type CellFormat =
  | "text"
  | "money"
  | "share"
  | "days"
  | "count"
  | "microseconds"
  | "elasticity"
  | "scientific"
  | "month"
  | "number";

const NUMBER_FORMAT: Record<Exclude<CellFormat, "text" | "money">, string> = {
  share: "0.0%",
  days: "#,##0",
  count: "#,##0",
  microseconds: '#,##0.0 "µs"',
  elasticity: "0.000",
  scientific: "0.0E+00",
  month: "mmm yyyy",
  number: "#,##0.00",
};

/** Money carries the sign of the active profile's currency. */
function numberFormat(format: Exclude<CellFormat, "text">): string {
  if (format !== "money") return NUMBER_FORMAT[format];
  const symbol = currencySymbol();
  return symbol ? `#,##0.00 "${symbol}"` : "#,##0.00";
}

export interface ReportColumn {
  header: string;
  format: CellFormat;
}

export interface Report {
  title: string;
  /** `[label, value]` lines under the title: where the numbers come from. */
  facts: [label: string, value: string][];
  columns: ReportColumn[];
  rows: Cell[][];
  sheetName: string;
  fileName: string;
}

// Excel wants ARGB; the colours are those of the design tokens.
const COLOR = {
  header: "FF14212E",
  headerText: "FFFFFFFF",
  zebra: "FFF3F5F7",
  line: "FFDCE2E8",
  ink: "FF15202B",
  muted: "FF566472",
} as const;
const FONT = "Calibri";
const [MIN_WIDTH, MAX_WIDTH] = [11, 60];
/** The filter button covers the end of a header. */
const FILTER_BUTTON = 4;

/** What Excel will show, to measure it: a number wider than its column turns into `###`. */
function shownText(value: Cell, format: CellFormat): string {
  if (value === null || value === undefined) return "";
  if (format === "month") return month(String(value));
  if (typeof value !== "number") return String(value);
  return format === "scientific" ? scientific(value) : byUnit(value, format);
}

/** Months are real dates in Excel, so that they sort and filter by year. */
function cellValue(value: Cell, format: CellFormat): string | number | boolean | Date | null {
  if (value === undefined || value === null) return null;
  if (format === "month") return new Date(`${String(value).slice(0, 10)}T00:00:00Z`);
  if (typeof value === "number" && !Number.isFinite(value)) return null;
  return value;
}

const wrapped = (text: string, width: number) => Math.ceil(text.length / (width - 1)) || 1;

/** Excel forbids these characters in a sheet name and allows 31 in all. */
export const sheetTitle = (text: string) =>
  text
    .replace(/[\\/?*[\]:]/gu, " ")
    .replace(/\s+/gu, " ")
    .trim()
    .slice(0, 31)
    .trim() || "Report";

export async function buildWorkbook(report: Report): Promise<Workbook> {
  const { default: ExcelJS } = await import("exceljs");
  const book = new ExcelJS.Workbook();
  book.creator = "KPI Tree & What-If Simulator";
  book.title = report.title;
  const headerRow = report.facts.length + 3;
  const sheet = book.addWorksheet(sheetTitle(report.sheetName), {
    views: [{ state: "frozen", ySplit: headerRow, showGridLines: false }],
    pageSetup: {
      orientation: "landscape",
      // A4. The package declares the enum without exporting its values.
      // eslint-disable-next-line @typescript-eslint/no-unsafe-enum-assignment
      paperSize: 9,
      fitToPage: true,
      fitToWidth: 1,
      fitToHeight: 0,
      printTitlesRow: `${headerRow}:${headerRow}`,
    },
  });

  sheet.columns = report.columns.map(({ header, format }, i) => {
    const cells = report.rows.map((row) => shownText(row[i], format).length);
    // The labels of the facts share the first column; their values may run to the right.
    const facts = i === 0 ? report.facts.map(([label]) => label.length) : [];
    const need = Math.max(header.length + FILTER_BUTTON, ...[...cells, ...facts].map((n) => n + 2));
    return { width: Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, need)) };
  });

  const title = sheet.getCell(1, 1);
  title.value = report.title;
  title.font = { name: FONT, size: 15, bold: true, color: { argb: COLOR.ink } };
  sheet.getRow(1).height = 24;
  report.facts.forEach(([label, value], i) => {
    const [name, text] = [sheet.getCell(i + 2, 1), sheet.getCell(i + 2, 2)];
    name.value = label;
    name.font = { name: FONT, size: 10, color: { argb: COLOR.muted } };
    text.value = value;
    text.font = { name: FONT, size: 10, bold: true, color: { argb: COLOR.ink } };
  });

  const border: Partial<Style>["border"] = {
    top: { style: "thin", color: { argb: COLOR.line } },
    bottom: { style: "thin", color: { argb: COLOR.line } },
    left: { style: "thin", color: { argb: COLOR.line } },
    right: { style: "thin", color: { argb: COLOR.line } },
  };
  const isNumeric = (format: CellFormat) => format !== "text" && format !== "month";
  const header = sheet.getRow(headerRow);
  header.height = 22;
  report.columns.forEach((column, i) => {
    const cell = header.getCell(i + 1);
    cell.value = column.header;
    cell.font = { name: FONT, size: 11, bold: true, color: { argb: COLOR.headerText } };
    cell.fill = { type: "pattern", pattern: "solid", fgColor: { argb: COLOR.header } };
    cell.alignment = {
      vertical: "middle",
      horizontal: isNumeric(column.format) ? "right" : "left",
    };
    cell.border = border;
  });

  report.rows.forEach((values, r) => {
    const row = sheet.getRow(headerRow + 1 + r);
    let lines = 1;
    report.columns.forEach(({ format }, c) => {
      const cell = row.getCell(c + 1);
      cell.value = cellValue(values[c], format);
      if (format !== "text") cell.numFmt = numberFormat(format);
      cell.font = { name: FONT, size: 11, color: { argb: COLOR.ink } };
      cell.alignment = {
        vertical: "top",
        horizontal: isNumeric(format) ? "right" : "left",
        wrapText: format === "text",
      };
      cell.border = border;
      if (r % 2 === 1) {
        cell.fill = { type: "pattern", pattern: "solid", fgColor: { argb: COLOR.zebra } };
      }
      lines = Math.max(
        lines,
        wrapped(shownText(values[c], format), sheet.getColumn(c + 1).width ?? MIN_WIDTH),
      );
    });
    if (lines > 1) row.height = Math.min(lines * 15, 400);
  });

  if (report.columns.length > 0) {
    sheet.autoFilter = {
      from: { row: headerRow, column: 1 },
      to: { row: headerRow + report.rows.length, column: report.columns.length },
    };
  }
  return book;
}

const XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";

/** Builds the report and hands it to the browser as a download. */
export async function downloadReport(report: Report): Promise<void> {
  const book = await buildWorkbook(report);
  const url = URL.createObjectURL(new Blob([await book.xlsx.writeBuffer()], { type: XLSX }));
  const link = document.createElement("a");
  link.href = url;
  link.download = report.fileName;
  link.click();
  // The download reads the blob after the click returns.
  setTimeout(() => {
    URL.revokeObjectURL(url);
  }, 10_000);
}
