import { ArrowDown, ArrowUp, FileSpreadsheet } from "lucide-react";
import { type KeyboardEvent, type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { type Cell as ExportCell, type CellFormat, downloadReport } from "@/lib/excel";
import { cn } from "@/lib/utils";
import { type ReportScope, useReport } from "@/shell/useReport";
import { Hint } from "./Hint";
import { useAnswer } from "./QueryState";
import { Button } from "./ui/button";

export interface Column<T> {
  id: string;
  header: string;
  title?: string;
  align?: "left" | "right";
  render: (row: T) => ReactNode;
  /** Makes the column sortable. */
  sort?: (row: T) => number | string | null;
  /** Raw value for the Excel report; the sort value is used when it is absent. */
  value?: (row: T) => ExportCell;
  /** Number format in the Excel report. */
  format?: CellFormat;
}

interface DataTableProps<T> {
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T) => string;
  /** Read by screen readers and used when the table is empty. */
  caption: string;
  /** Offers the table as an Excel report; the name becomes part of the file name. */
  exportName?: string;
  /** What the report says about the origin of its numbers besides the filters of the page. */
  exportScope?: ReportScope;
  initialSort?: { id: string; desc: boolean };
  /** The row that the page speaks about. */
  isMarked?: (row: T) => boolean;
  /** Scrolls the marked row into view when the table appears: for a row a link points at. */
  revealMarked?: boolean;
  maxHeight?: number;
  toolbar?: ReactNode;
  footer?: ReactNode;
  empty?: ReactNode;
}

function compare(a: number | string | null, b: number | string | null): number {
  if (a === null || b === null) return a === b ? 0 : a === null ? 1 : -1;
  if (typeof a === "number" && typeof b === "number") return a - b;
  return String(a).localeCompare(String(b));
}

/** The text of a header; its explanation opens on hover and on focus. */
function HeaderText<T>({
  column: c,
  icon,
  onSort,
}: {
  column: Column<T>;
  icon: ReactNode;
  onSort: () => void;
}) {
  if (!c.sort) return c.header;
  const button = (
    <button
      type="button"
      className={cn(
        "inline-flex items-center gap-1 rounded-xs hover:text-ink",
        c.title && "underline decoration-line-strong decoration-dotted underline-offset-4",
      )}
      onClick={onSort}
    >
      {c.header}
      {icon}
    </button>
  );
  return c.title ? <Hint content={c.title}>{button}</Hint> : button;
}

/**
 * Sortable table with an Excel report. The body is one tab stop: arrow keys move between the
 * explainable numbers, so a long table does not trap keyboard users.
 */
export function DataTable<T>({
  columns,
  rows,
  rowKey,
  caption,
  exportName,
  exportScope,
  initialSort,
  isMarked,
  revealMarked = false,
  maxHeight = 420,
  toolbar,
  footer,
  empty,
}: DataTableProps<T>) {
  const [sort, setSort] = useState(initialSort);
  const report = useReport();
  const { updating } = useAnswer();
  const [exporting, setExporting] = useState<"idle" | "busy" | "failed">("idle");
  const body = useRef<HTMLTableSectionElement>(null);
  useEffect(() => {
    if (!revealMarked) return;
    body.current?.querySelector("tr[aria-current]")?.scrollIntoView({ block: "center" });
  }, [revealMarked]);

  const sorted = useMemo(() => {
    const key = columns.find((c) => c.id === sort?.id)?.sort;
    if (!key || !sort) return rows;
    return [...rows].sort((x, y) => {
      const [a, b] = [key(x), key(y)];
      if (a === null || b === null) return compare(a, b); // missing values stay last
      return sort.desc ? compare(b, a) : compare(a, b);
    });
  }, [rows, columns, sort]);

  const exportExcel = () => {
    const used = columns.filter((c) => c.value ?? c.sort);
    setExporting("busy");
    downloadReport({
      ...report(caption, exportName ?? "table", exportScope),
      columns: used.map((c) => ({ header: c.header, format: c.format ?? "text" })),
      rows: sorted.map((row) => used.map((c) => (c.value ?? c.sort)?.(row))),
    }).then(
      () => {
        setExporting("idle");
      },
      () => {
        setExporting("failed");
      },
    );
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTableSectionElement>) => {
    const step = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[
      event.key
    ];
    const cell = (event.target as HTMLElement).closest("td,th");
    const tr = cell?.parentElement;
    if (!step || !cell || !tr || !body.current) return;
    event.preventDefault();
    const trs = [...body.current.rows];
    let r = trs.indexOf(tr as HTMLTableRowElement);
    let c = [...tr.children].indexOf(cell);
    const [dr = 0, dc = 0] = step;
    for (;;) {
      r += dr;
      c += dc;
      const next = trs[r]?.cells[c];
      if (!next) return;
      const target = next.querySelector<HTMLElement>("button,a");
      if (target) {
        target.focus();
        return;
      }
    }
  };

  /** Keeps exactly one tab stop inside the body. */
  const setTabStop = (active: HTMLElement | null) => {
    const targets = [...(body.current?.querySelectorAll<HTMLElement>("button,a") ?? [])];
    const stop = active && targets.includes(active) ? active : targets[0];
    for (const el of targets) el.tabIndex = el === stop ? 0 : -1;
  };

  return (
    <div className="space-y-3">
      {(toolbar ?? exportName) && (
        <div className="flex flex-wrap items-center justify-between gap-2" data-print="hide">
          <div className="flex min-w-0 flex-wrap items-center gap-2">{toolbar}</div>
          {exportName && (
            <div className="flex items-center gap-2">
              <span role="status" className="text-xs text-negative">
                {exporting === "failed" && "The report could not be built. Try again."}
              </span>
              <Button
                onClick={exportExcel}
                // Until the new answer is here, the filters on screen do not describe these rows.
                disabled={rows.length === 0 || exporting === "busy" || updating}
              >
                <FileSpreadsheet aria-hidden className="size-4" />
                {exporting === "busy" ? "Exporting…" : "Export Excel"}
              </Button>
            </div>
          )}
        </div>
      )}
      <div
        className="print-expand overflow-auto rounded border border-line"
        style={{ maxHeight }}
        // A scroll container needs a focus stop when it has no focusable content of its own.
        tabIndex={0}
        role="region"
        aria-label={caption}
      >
        <table className="w-full border-separate border-spacing-0 text-sm">
          <caption className="sr-only">{caption}</caption>
          <thead>
            <tr>
              {columns.map((c) => {
                const active = sort?.id === c.id;
                const Icon = active && sort.desc ? ArrowDown : ArrowUp;
                return (
                  <th
                    key={c.id}
                    scope="col"
                    aria-sort={active ? (sort.desc ? "descending" : "ascending") : undefined}
                    className={cn(
                      "sticky top-0 z-10 border-b border-line bg-sunken px-3 py-2 text-xs font-semibold whitespace-nowrap text-ink-muted",
                      c.align === "right" ? "text-right" : "text-left",
                    )}
                  >
                    <HeaderText
                      column={c}
                      icon={<Icon aria-hidden className={cn("size-3", !active && "opacity-0")} />}
                      onSort={() => {
                        setSort({ id: c.id, desc: active ? !sort.desc : c.align === "right" });
                      }}
                    />
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody
            ref={(el) => {
              body.current = el;
              setTabStop(
                el?.contains(document.activeElement)
                  ? (document.activeElement as HTMLElement)
                  : null,
              );
            }}
            onKeyDown={onKeyDown}
            onFocus={(event) => {
              setTabStop(event.target);
            }}
          >
            {sorted.map((row) => (
              <tr
                key={rowKey(row)}
                {...(isMarked?.(row) ? { "aria-current": "true" as const } : {})}
                className="group hover:bg-accent-tint/50 aria-[current]:bg-accent-tint"
              >
                {columns.map((c, i) => {
                  const Cell = i === 0 ? "th" : "td";
                  return (
                    <Cell
                      key={c.id}
                      {...(i === 0 ? { scope: "row" as const } : {})}
                      className={cn(
                        "border-b border-line px-3 py-1.5 font-normal group-last:border-b-0",
                        i === 0 &&
                          "group-aria-[current]:shadow-[inset_3px_0_0_var(--color-accent)]",
                        c.align === "right" ? "text-right whitespace-nowrap" : "text-left",
                      )}
                    >
                      {c.render(row)}
                    </Cell>
                  );
                })}
              </tr>
            ))}
          </tbody>
          {footer}
        </table>
        {rows.length === 0 && (empty ?? <p className="p-6 text-center text-ink-muted">No rows.</p>)}
      </div>
    </div>
  );
}
