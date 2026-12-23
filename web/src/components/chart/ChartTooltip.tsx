import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { cn } from "@/lib/utils";

export interface TooltipRow {
  label: string;
  value: string;
  tone?: "positive" | "negative" | "muted" | undefined;
}

export interface ChartTooltipProps {
  title: string;
  /** How much. */
  rows: TooltipRow[];
  /** Where from: the formula or the source of the number. */
  source: ReactNode;
  /** How far to trust it. */
  trust: ReactNode;
}

const TONE = { positive: "text-positive", negative: "text-negative", muted: "text-ink-muted" };

/** Every tooltip answers the same three questions (KB §6.2): how much, where from, how sure. */
export function ChartTooltip({ title, rows, source, trust }: ChartTooltipProps) {
  return (
    <div className="max-w-[340px] min-w-[220px] rounded border border-line bg-surface p-3 font-sans text-xs whitespace-normal text-ink shadow-lg">
      <p className="mb-1.5 text-sm font-semibold">{title}</p>
      <dl className="grid grid-cols-[1fr_auto] gap-x-4 gap-y-0.5">
        {rows.map((row) => (
          <div key={row.label} className="contents">
            <dt className="text-ink-muted">{row.label}</dt>
            <dd className={cn("text-right font-medium tabular-nums", row.tone && TONE[row.tone])}>
              {row.value}
            </dd>
          </div>
        ))}
      </dl>
      <div className="mt-2 space-y-1 border-t border-line pt-2 text-ink-muted">
        <p>
          <span className="font-medium text-ink">From </span>
          {source}
        </p>
        <p>
          <span className="font-medium text-ink">Trust </span>
          {trust}
        </p>
      </div>
    </div>
  );
}

/** The tooltip as markup for an ECharts formatter; React escapes every value. */
export function tooltipHtml(props: ChartTooltipProps): string {
  return renderToStaticMarkup(<ChartTooltip {...props} />);
}
