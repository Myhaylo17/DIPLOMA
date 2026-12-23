import { ChevronRight } from "lucide-react";
import { useState } from "react";
import type { ReportScope } from "@/shell/useReport";
import { type Column, DataTable } from "./DataTable";

interface ChartTableProps<T> {
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T) => string;
  caption: string;
  exportName: string;
  exportScope?: ReportScope;
}

/**
 * The numbers behind a chart. Marks of a chart react to the mouse only, so this is the way to its
 * values and their explanations from the keyboard and with a screen reader.
 */
export function ChartTable<T>(props: ChartTableProps<T>) {
  const [open, setOpen] = useState(false);
  return (
    <div className="mt-2" data-print="hide">
      <button
        type="button"
        aria-expanded={open}
        className="inline-flex items-center gap-1 rounded-xs text-sm text-accent hover:underline"
        onClick={() => {
          setOpen(!open);
        }}
      >
        <ChevronRight aria-hidden className={open ? "size-3.5 rotate-90" : "size-3.5"} />
        {open ? "Hide the table" : "Show as table"}
        <span className="sr-only">: {props.caption}</span>
      </button>
      {open && (
        <div className="mt-2">
          <DataTable {...props} maxHeight={320} />
        </div>
      )}
    </div>
  );
}
