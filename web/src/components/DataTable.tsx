import { ArrowDown, ArrowUp, Download } from "lucide-react";
import { type KeyboardEvent, type ReactNode, useMemo, useRef, useState } from "react";
import { type CsvCell, downloadCsv, toCsv } from "@/lib/csv";
import { cn } from "@/lib/utils";
import { Button } from "./ui/button";

export interface Column<T> {
  id: string;
  header: string;
  title?: string;
  align?: "left" | "right";
  render: (row: T) => ReactNode;
  /** Makes the column sortable. */
  sort?: (row: T) => number | string | null;
  /** Raw value for the CSV export; the sort value is used when it is absent. */
  csv?: (row: T) => CsvCell;
}

interface DataTableProps<T> {
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T) => string;
  /** Read by screen readers and used when the table is empty. */
  caption: string;
  csvName?: string;
  initialSort?: { id: string; desc: boolean };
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

/**
 * Sortable table with CSV export. The body is one tab stop: arrow keys move between the
 * explainable numbers, so a long table does not trap keyboard users.
 */
export function DataTable<T>({
  columns,
  rows,
  rowKey,
  caption,
  csvName,
  initialSort,
  maxHeight = 420,
  toolbar,
  footer,
  empty,
}: DataTableProps<T>) {
  const [sort, setSort] = useState(initialSort);
  const body = useRef<HTMLTableSectionElement>(null);

  const sorted = useMemo(() => {
    const key = columns.find((c) => c.id === sort?.id)?.sort;
    if (!key || !sort) return rows;
    return [...rows].sort((x, y) => {
      const [a, b] = [key(x), key(y)];
      if (a === null || b === null) return compare(a, b); // missing values stay last
      return sort.desc ? compare(b, a) : compare(a, b);
    });
  }, [rows, columns, sort]);

  const exportCsv = () => {
    const used = columns.filter((c) => c.csv ?? c.sort);
    const lines = sorted.map((row) => used.map((c) => (c.csv ?? c.sort)?.(row)));
    downloadCsv(
      `${csvName ?? "table"}.csv`,
      toCsv(
        used.map((c) => c.header),
        lines,
      ),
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
      {(toolbar ?? csvName) && (
        <div className="flex flex-wrap items-center justify-between gap-2" data-print="hide">
          <div className="flex flex-wrap items-center gap-2">{toolbar}</div>
          {csvName && (
            <Button onClick={exportCsv} disabled={rows.length === 0}>
              <Download aria-hidden className="size-4" /> Export CSV
            </Button>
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
                    title={c.title}
                    aria-sort={active ? (sort.desc ? "descending" : "ascending") : undefined}
                    className={cn(
                      "sticky top-0 z-10 border-b border-line bg-sunken px-3 py-2 text-xs font-semibold whitespace-nowrap text-ink-muted",
                      c.align === "right" ? "text-right" : "text-left",
                    )}
                  >
                    {c.sort ? (
                      <button
                        type="button"
                        className="inline-flex items-center gap-1 rounded-xs hover:text-ink"
                        onClick={() => {
                          setSort({ id: c.id, desc: active ? !sort.desc : c.align === "right" });
                        }}
                      >
                        {c.header}
                        <Icon aria-hidden className={cn("size-3", !active && "opacity-0")} />
                      </button>
                    ) : (
                      c.header
                    )}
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
              <tr key={rowKey(row)} className="group hover:bg-accent-tint/50">
                {columns.map((c, i) => {
                  const Cell = i === 0 ? "th" : "td";
                  return (
                    <Cell
                      key={c.id}
                      {...(i === 0 ? { scope: "row" as const } : {})}
                      className={cn(
                        "border-b border-line px-3 py-1.5 font-normal group-last:border-b-0",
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
