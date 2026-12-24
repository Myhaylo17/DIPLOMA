/**
 * Turns a table into a formatted Excel report. ExcelJS is large, so it is loaded only when a report
 * is built, never with the page.
 */
import type { Borders, Workbook, Worksheet } from "exceljs";
import { byUnit, currencySymbol, month, scientific } from "./format";

/** A number that has the format of its own, where the format of its column does not fit. */
export interface Formatted {
  value: number | null;
  format: Exclude<CellFormat, "text">;
}

export type Cell = string | number | boolean | null | undefined | Formatted;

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

export interface Table {
  /** A line above the header, for a sheet that holds more than one table. */
  heading?: string;
  columns: ReportColumn[];
  rows: Cell[][];
}

/** One worksheet: a title, lines about its origin, a table and perhaps more tables below it. */
export interface Sheet extends Table {
  title: string;
  /** `[label, value]` lines under the title: where the numbers come from. */
  facts: [label: string, value: string][];
  sheetName: string;
  /** Tables under the first one; only the first has a filter and a frozen header. */
  more?: Table[];
}

export interface Report extends Sheet {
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

/** The value of a cell and its format: the cell's own, or the one of its column. */
function resolve(cell: Cell, column: CellFormat): [Exclude<Cell, Formatted>, CellFormat] {
  return typeof cell === "object" && cell !== null ? [cell.value, cell.format] : [cell, column];
}

/** What Excel will show, to measure it: a number wider than its column turns into `###`. */
function shownText(cell: Cell, column: CellFormat): string {
  const [value, format] = resolve(cell, column);
  if (value === null || value === undefined) return "";
  if (format === "month") return month(String(value));
  if (typeof value !== "number") return String(value);
  return format === "scientific" ? scientific(value) : byUnit(value, format);
}

/** Months are real dates in Excel, so that they sort and filter by year. */
function cellValue(
  value: Exclude<Cell, Formatted>,
  format: CellFormat,
): string | number | boolean | Date | null {
  if (value === undefined || value === null) return null;
  if (format === "month") return new Date(`${String(value).slice(0, 10)}T00:00:00Z`);
  if (typeof value === "number" && !Number.isFinite(value)) return null;
  return value;
}

const wrapped = (text: string, width: number) => Math.ceil(text.length / (width - 1)) || 1;

const MAX_SHEET_NAME = 31;

/** Excel forbids these characters in a sheet name and allows 31 in all. */
export const sheetTitle = (text: string) =>
  text
    .replace(/[\\/?*[\]:]/gu, " ")
    .replace(/\s+/gu, " ")
    .trim()
    .replace(/^'+|'+$/gu, "")
    .slice(0, MAX_SHEET_NAME)
    .trim() || "Report";

/** Legal names, one per request; Excel compares names without regard to case. */
export function sheetNames(names: string[]): string[] {
  const used = new Set<string>();
  return names.map((name) => {
    const base = sheetTitle(name);
    let candidate = base;
    for (let n = 2; used.has(candidate.toLowerCase()); n++) {
      const suffix = ` (${n})`;
      candidate = `${sheetTitle(base.slice(0, MAX_SHEET_NAME - suffix.length))}${suffix}`;
    }
    used.add(candidate.toLowerCase());
    return candidate;
  });
}

const BORDER: Partial<Borders> = {
  top: { style: "thin", color: { argb: COLOR.line } },
  bottom: { style: "thin", color: { argb: COLOR.line } },
  left: { style: "thin", color: { argb: COLOR.line } },
  right: { style: "thin", color: { argb: COLOR.line } },
};
const isNumeric = (format: CellFormat) => format !== "text" && format !== "month";

/** Writes a header and its rows from `first`; returns the first row after the table. */
function writeTable(sheet: Worksheet, { columns, rows }: Table, first: number): number {
  const header = sheet.getRow(first);
  header.height = 22;
  columns.forEach((column, i) => {
    const cell = header.getCell(i + 1);
    cell.value = column.header;
    cell.font = { name: FONT, size: 11, bold: true, color: { argb: COLOR.headerText } };
    cell.fill = { type: "pattern", pattern: "solid", fgColor: { argb: COLOR.header } };
    cell.alignment = {
      vertical: "middle",
      horizontal: isNumeric(column.format) ? "right" : "left",
    };
    cell.border = BORDER;
  });

  rows.forEach((values, r) => {
    const row = sheet.getRow(first + 1 + r);
    let lines = 1;
    columns.forEach((column, c) => {
      const cell = row.getCell(c + 1);
      const [value, format] = resolve(values[c], column.format);
      cell.value = cellValue(value, format);
      if (format !== "text") cell.numFmt = numberFormat(format);
      cell.font = { name: FONT, size: 11, color: { argb: COLOR.ink } };
      cell.alignment = {
        vertical: "top",
        horizontal: isNumeric(format) ? "right" : "left",
        wrapText: format === "text",
      };
      cell.border = BORDER;
      if (r % 2 === 1) {
        cell.fill = { type: "pattern", pattern: "solid", fgColor: { argb: COLOR.zebra } };
      }
      lines = Math.max(
        lines,
        wrapped(shownText(values[c], column.format), sheet.getColumn(c + 1).width ?? MIN_WIDTH),
      );
    });
    if (lines > 1) row.height = Math.min(lines * 15, 400);
  });
  return first + 1 + rows.length;
}

/** Writes one worksheet; the single-table export and the multi-sheet workbook both come here. */
function writeSheet(book: Workbook, report: Sheet, name: string): void {
  const tables: Table[] = [report, ...(report.more ?? [])];
  const headerRow = report.facts.length + 3;
  const sheet = book.addWorksheet(name, {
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

  const width = Math.max(...tables.map((t) => t.columns.length));
  sheet.columns = Array.from({ length: width }, (_, i) => {
    const needs = tables.flatMap(({ columns, rows }) => {
      const column = columns[i];
      if (!column) return [];
      const header = column.header.length + FILTER_BUTTON;
      return [header, ...rows.map((row) => shownText(row[i], column.format).length + 2)];
    });
    // The labels of the facts share the first column; their values may run to the right.
    const facts = i === 0 ? report.facts.map(([label]) => label.length + 2) : [];
    return { width: Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, ...needs, ...facts)) };
  });

  const title = sheet.getCell(1, 1);
  title.value = report.title;
  title.font = { name: FONT, size: 15, bold: true, color: { argb: COLOR.ink } };
  sheet.getRow(1).height = 24;
  report.facts.forEach(([label, value], i) => {
    const [key, text] = [sheet.getCell(i + 2, 1), sheet.getCell(i + 2, 2)];
    key.value = label;
    key.font = { name: FONT, size: 10, color: { argb: COLOR.muted } };
    text.value = value;
    text.font = { name: FONT, size: 10, bold: true, color: { argb: COLOR.ink } };
  });

  let next = headerRow;
  tables.forEach((table, i) => {
    if (i > 0) {
      next += 1;
      if (table.heading) {
        const heading = sheet.getCell(next, 1);
        heading.value = table.heading;
        heading.font = { name: FONT, size: 12, bold: true, color: { argb: COLOR.ink } };
        next += 1;
      }
    }
    next = writeTable(sheet, table, next);
  });

  if (report.columns.length > 0) {
    sheet.autoFilter = {
      from: { row: headerRow, column: 1 },
      to: { row: headerRow + report.rows.length, column: report.columns.length },
    };
  }
}

/**
 * One workbook of several sheets, each with a legal name that no other sheet has. `check` may throw
 * once the library is loaded, before anything is written.
 */
export async function buildWorkbookOf(
  title: string,
  sheets: Sheet[],
  check?: () => void,
): Promise<Workbook> {
  const { default: ExcelJS } = await import("exceljs");
  check?.();
  const book = new ExcelJS.Workbook();
  book.creator = "KPI Tree & What-If Simulator";
  book.title = title;
  const names = sheetNames(sheets.map((s) => s.sheetName));
  sheets.forEach((sheet, i) => {
    writeSheet(book, sheet, names[i] ?? sheetTitle(sheet.sheetName));
  });
  return book;
}

export const buildWorkbook = (report: Report): Promise<Workbook> =>
  buildWorkbookOf(report.title, [report]);

const XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";

/** Hands a workbook to the browser as a download. */
async function download(book: Workbook, fileName: string): Promise<void> {
  const url = URL.createObjectURL(new Blob([await book.xlsx.writeBuffer()], { type: XLSX }));
  const link = document.createElement("a");
  link.href = url;
  link.download = fileName;
  link.click();
  // The download reads the blob after the click returns.
  setTimeout(() => {
    URL.revokeObjectURL(url);
  }, 10_000);
}

/** Builds the report and hands it to the browser as a download. */
export const downloadReport = async (report: Report): Promise<void> =>
  download(await buildWorkbook(report), report.fileName);

/** Builds a workbook of several sheets and hands it to the browser as a download. */
export async function downloadSheets(
  title: string,
  sheets: Sheet[],
  fileName: string,
  check?: () => void,
): Promise<void> {
  await download(await buildWorkbookOf(title, sheets, check), fileName);
}
