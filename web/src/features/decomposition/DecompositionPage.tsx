import { useCallback, useMemo, useState } from "react";
import { useDecompositionQuery } from "@/api/queries";
import type { DecompositionQuery, DecompositionResponse, Num as NumValue } from "@/api/types";
import { Chart } from "@/components/chart/Chart";
import { Notices } from "@/components/Notices";
import { Num } from "@/components/Num";
import { Panel } from "@/components/Panel";
import { EmptyState, QueryState } from "@/components/QueryState";
import { Segmented } from "@/components/Segmented";
import { byUnit, period } from "@/lib/format";
import { cn } from "@/lib/utils";
import { isStructureFactor, metricDirection, useApp } from "@/state/appContext";
import { BreakdownTable } from "./BreakdownTable";
import { KpiTree } from "./KpiTree";
import {
  isExact,
  residualText,
  type Tone,
  waterfallBars,
  waterfallHeight,
  waterfallOption,
} from "./waterfall";

/** `P0 + effects = P1` as the closing line of a ledger, with the residual under a double rule. */
function BalanceLine({ data }: { data: DecompositionResponse }) {
  const { meta } = useApp();
  const exact = isExact(data);
  const figure = (
    caption: string,
    num: NumValue,
    options: { change?: boolean; rule?: boolean },
  ) => (
    <div>
      <p className="font-sans text-xs text-ink-muted">{caption}</p>
      <Num
        num={num}
        unit={data.unit}
        compact
        label={caption}
        className={cn("text-lg font-semibold", options.rule && "reconciled")}
        {...(options.change ? { direction: metricDirection(meta, data.metric_id) } : {})}
      />
    </div>
  );
  return (
    <section
      aria-label="Reconciliation"
      className="flex flex-wrap items-end gap-x-5 gap-y-3 border-l-4 border-accent pl-4 font-display"
    >
      {figure(`P0 · ${period(data.base.start, data.base.end)}`, data.base_value, {})}
      <span aria-hidden className="pb-0.5 text-lg text-ink-muted">
        +
      </span>
      {figure("Sum of the effects", data.change, { change: true })}
      <span aria-hidden className="pb-0.5 text-lg text-ink-muted">
        =
      </span>
      {figure(`P1 · ${period(data.comparison.start, data.comparison.end)}`, data.comparison_value, {
        rule: exact,
      })}
      <div
        data-testid="residual"
        className={cn(
          "ml-2 rounded border px-2.5 py-1 text-sm font-semibold",
          exact
            ? "border-positive/40 bg-positive-tint text-positive"
            : "border-warning/40 bg-warning-tint text-warning",
        )}
      >
        Residual: <Num num={data.residual} text={residualText(data)} label="Residual" />
      </div>
    </section>
  );
}

export function DecompositionPage() {
  const { meta, scope, url } = useApp();
  const zeroMode = url.zeroMode ?? meta.zero_modes[0]?.id;
  const query = useDecompositionQuery({
    ...scope,
    ...(zeroMode ? { zero_mode: zeroMode as NonNullable<DecompositionQuery["zero_mode"]> } : {}),
  });
  const [highlighted, setHighlighted] = useState<string | null>(null);
  const highlight = useCallback((factor: string | null) => {
    setHighlighted(factor);
  }, []);

  const data = query.data;
  const option = useMemo(() => {
    if (!data) return null;
    const direction = metricDirection(meta, data.metric_id);
    const tone = (id: string, value: number): Tone => {
      // A float error of a hryvnia's fraction is neither good nor bad.
      const nothing = Math.abs(value) < 0.005;
      if (nothing || direction === "neutral" || isStructureFactor(meta, id)) return "neutral";
      return value > 0 === (direction === "good-up") ? "positive" : "negative";
    };
    return waterfallOption(data, { tone });
  }, [data, meta]);

  return (
    <QueryState
      query={query}
      height={640}
      empty={(d) =>
        d.segments.length === 0 && (
          <EmptyState title="No segments in this selection">
            Choose another period or remove a filter.
          </EmptyState>
        )
      }
    >
      {(d) => (
        <div className="space-y-5">
          <BalanceLine data={d} />
          <div className="grid gap-4 xl:grid-cols-2">
            <Panel
              title="KPI tree"
              hint="What each node added to the change. Point at a factor to find it in the waterfall."
            >
              <KpiTree data={d} highlighted={highlighted} onHover={highlight} />
            </Panel>
            <Panel
              title="LMDI waterfall"
              hint="From P0 to P1 through every factor. The axis does not start at zero."
              actions={
                zeroMode && (
                  <Segmented
                    label="Treatment of zero segments"
                    value={zeroMode}
                    options={meta.zero_modes.map((m) => ({ value: m.id, label: m.label }))}
                    onChange={(id) => {
                      url.patch({ zero_mode: id });
                    }}
                  />
                )
              }
            >
              {option && (
                <Chart
                  option={option}
                  height={waterfallHeight(d)}
                  highlight={waterfallBars(d).findIndex((b) => b.id === highlighted)}
                  label={`Waterfall of ${d.metric_label} from ${byUnit(d.base_value.value, d.unit)} to ${byUnit(d.comparison_value.value, d.unit)}`}
                  onHover={(event) => {
                    const mark = event?.data as { stepId?: unknown } | undefined;
                    const step = d.steps.find((s) => s.id === mark?.stepId && s.kind === "factor");
                    highlight(step?.id ?? null);
                  }}
                />
              )}
              <p className="mt-2 text-xs text-ink-muted">
                Grey bars are structure (mix) effects. Their sign depends on the segment and the
                base level: read them per segment below, not as good or bad.
              </p>
            </Panel>
          </div>
          <Panel
            title="Contributions by segment"
            hint="Every column adds up to the level above. Open a value to see what is inside."
          >
            {/* Another filter has other segments: a path into the old ones would end nowhere. */}
            <BreakdownTable key={`${d.metric_id}:${url.filtersText ?? ""}`} data={d} />
          </Panel>
          <Notices notices={d.notices} />
        </div>
      )}
    </QueryState>
  );
}
