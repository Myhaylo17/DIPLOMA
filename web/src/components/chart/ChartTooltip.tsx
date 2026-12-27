import { renderToStaticMarkup } from "react-dom/server";
import { TOOLTIP_SURFACE } from "@/components/Hint";
import { cn } from "@/lib/utils";

export interface TooltipRow {
  label: string;
  value: string;
  tone?: "positive" | "negative" | undefined;
}

export interface ChartTooltipProps {
  title: string;
  /** A short second line: a date range, a formula of one line. */
  subtitle?: string | undefined;
  /** Two to five aligned figures in all, the main one first; formulas and SQL are in the drawer. */
  rows: TooltipRow[];
  /** A second group with its own heading, counted in the same limit. */
  group?: { title: string; rows: TooltipRow[] } | undefined;
  /** Only when the figures above must not be taken at face value. */
  warning?: string | undefined;
}

const TONE = { positive: "text-positive", negative: "text-negative" };

function Rows({ rows, lead }: { rows: TooltipRow[]; lead?: boolean }) {
  return (
    <dl className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-6 gap-y-1">
      {rows.map((row, i) => (
        <div key={row.label} className="contents">
          <dt className="text-ink-muted">{row.label}</dt>
          <dd
            className={cn(
              "text-right font-mono whitespace-nowrap tabular-nums lining-nums",
              lead && i === 0 ? "font-semibold" : "font-medium",
              row.tone && TONE[row.tone],
            )}
          >
            {row.value}
          </dd>
        </div>
      ))}
    </dl>
  );
}

/** A heading and a few aligned figures: what helps to decide while pointing (A-040). */
export function ChartTooltip({ title, subtitle, rows, group, warning }: ChartTooltipProps) {
  return (
    <div className={cn(TOOLTIP_SURFACE, "max-w-[340px] min-w-[200px] font-sans")}>
      <div className="border-b border-line px-3 py-2">
        <p className="text-sm font-semibold">{title}</p>
        {subtitle && <p className="mt-0.5 text-ink-muted">{subtitle}</p>}
      </div>
      <div className="space-y-2 px-3 py-2">
        <Rows rows={rows} lead />
        {group && group.rows.length > 0 && (
          <div>
            <p className="mb-1 font-medium">{group.title}</p>
            <Rows rows={group.rows} />
          </div>
        )}
      </div>
      {warning && (
        <p className="rounded-b-md border-t border-warning/30 bg-warning-tint px-3 py-1.5 text-warning">
          {warning}
        </p>
      )}
    </div>
  );
}

/** The tooltip as markup for an ECharts formatter; React escapes every value. */
export function tooltipHtml(props: ChartTooltipProps): string {
  return renderToStaticMarkup(<ChartTooltip {...props} />);
}
