import { useMemo } from "react";
import type { Kpi } from "@/api/types";
import { fade, TREND_WIDTH } from "@/components/chart/axis";
import { Chart } from "@/components/chart/Chart";
import { tooltipHtml } from "@/components/chart/ChartTooltip";
import type { ChartOption, LineSeriesOption } from "@/components/chart/echarts";
import { Num } from "@/components/Num";
import { byUnit, changeByUnit, date, EMPTY, relativeChange } from "@/lib/format";
import { color } from "@/theme/tokens";

export function sparkline(kpi: Kpi): ChartOption {
  const points = kpi.sparkline;
  const last = points.findLastIndex((p) => p.value !== null);
  const line: LineSeriesOption = {
    type: "line",
    data: points.map((p, i) => ({
      value: p.value?.value ?? null,
      ...(p.value ? { explainKey: p.value.explain_key } : {}),
      symbol: i === last ? "circle" : "none",
      symbolSize: 7,
    })),
    showSymbol: true,
    lineStyle: { color: color.accent, width: TREND_WIDTH },
    areaStyle: fade(color.accent),
    itemStyle: { color: color.accent },
  };
  return {
    grid: { left: 4, right: 6, top: 6, bottom: 6 },
    xAxis: { type: "category", show: false, data: points.map((p) => p.date), boundaryGap: false },
    yAxis: { type: "value", show: false, scale: true },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "line", lineStyle: { color: color.lineStrong, width: 1 } },
      formatter: (params) => {
        const item = Array.isArray(params) ? params[0] : params;
        const i = item?.dataIndex ?? 0;
        const value = points[i]?.value?.value ?? null;
        const before = points[i - 1]?.value?.value ?? null;
        const step = value === null || before === null ? null : value - before;
        return tooltipHtml({
          title: date(points[i]?.date ?? ""),
          rows: [
            { label: kpi.label, value: value === null ? EMPTY : byUnit(value, kpi.unit) },
            {
              label: "vs the day before",
              value: step === null ? EMPTY : changeByUnit(step, kpi.unit),
              tone: step
                ? step > 0 === kpi.higher_is_better
                  ? "positive"
                  : "negative"
                : undefined,
            },
          ],
        });
      },
    },
    series: [line],
  };
}

export function KpiCard({ kpi }: { kpi: Kpi }) {
  const option = useMemo(() => sparkline(kpi), [kpi]);
  const direction = kpi.higher_is_better ? "good-up" : "good-down";
  return (
    <article className="panel min-w-0 rounded-card border border-line bg-surface shadow-card p-4">
      <h2 className="text-sm text-ink-muted">{kpi.label}</h2>
      <p className="font-display text-2xl leading-tight font-semibold">
        <Num num={kpi.comparison} unit={kpi.unit} compact label={`${kpi.label}, P1`} />
      </p>
      <p className="mt-0.5 flex flex-wrap items-baseline gap-x-2">
        <Num
          num={kpi.change}
          unit={kpi.unit}
          compact
          direction={direction}
          className="font-medium"
          label={`${kpi.label}, change`}
        />
        {/* The change of a share is already relative; a percentage of it would mislead. */}
        {kpi.unit !== "share" && kpi.change_pct && (
          <Num
            num={kpi.change_pct}
            text={relativeChange(kpi.change_pct.value, kpi.base?.value ?? null)}
            className="text-ink-muted"
            label={`${kpi.label}, relative change`}
          />
        )}
        <span className="text-xs text-ink-muted">
          from <Num num={kpi.base} unit={kpi.unit} compact label={`${kpi.label}, P0`} />
        </span>
      </p>
      <Chart
        option={option}
        height={52}
        label={`${kpi.label} per day in the comparison period`}
        className="mt-2"
      />
    </article>
  );
}
