import { CalendarRange } from "lucide-react";
import { useMemo, useState } from "react";
import type { OverviewResponse, Week } from "@/api/types";
import {
  axisLabel,
  axisLine,
  crosshair,
  fade,
  splitLine,
  TREND_WIDTH,
} from "@/components/chart/axis";
import { Chart } from "@/components/chart/Chart";
import { ChartTable } from "@/components/ChartTable";
import type { Column } from "@/components/DataTable";
import { Num } from "@/components/Num";
import { tooltipHtml } from "@/components/chart/ChartTooltip";
import type { ChartOption } from "@/components/chart/echarts";
import { Panel } from "@/components/Panel";
import { EmptyState } from "@/components/QueryState";
import { Button } from "@/components/ui/button";
import { addDays, byUnit, changeByUnit, EMPTY, period, tick } from "@/lib/format";
import type { CellFormat } from "@/lib/excel";
import { useApp } from "@/state/appContext";
import type { Periods } from "@/state/urlState";
import { color } from "@/theme/tokens";

const FULL_WEEK = 7;

/** Weeks `first..last` of both curves as a new pair of periods. */
export function periodsOfWeeks(weeks: Week[], first: number, last: number): Periods | null {
  const picked = weeks
    .slice(first, last + 1)
    .filter((w) => w.base_days > 0 && w.comparison_days > 0);
  const [a, z] = [picked[0], picked.at(-1)];
  if (!a || !z) return null;
  return {
    base_from: a.base_start,
    base_to: addDays(z.base_start, z.base_days),
    period_from: a.comparison_start,
    period_to: addDays(z.comparison_start, z.comparison_days),
  };
}

export function trend(data: OverviewResponse, unit: string): ChartOption {
  const { weekly } = data;
  const sides = [
    { id: "base", days: "base_days", name: "P0", color: color.basePeriod, period: data.base },
    {
      id: "comparison",
      days: "comparison_days",
      name: "P1",
      color: color.accent,
      period: data.comparison,
    },
  ] as const;
  const names = sides.map((s) => `${s.name} · ${period(s.period.start, s.period.end)}`);

  return {
    grid: { left: 64, right: 24, top: 40, bottom: 28 },
    legend: { top: 0, left: 0, icon: "circle", itemWidth: 8, itemHeight: 8, data: names },
    xAxis: {
      type: "category",
      data: weekly.map((w) => `Week ${w.index + 1}`),
      axisLabel,
      axisLine,
      axisTick: { show: false },
    },
    yAxis: {
      type: "value",
      scale: true,
      axisLabel: {
        ...axisLabel,
        formatter: (v: number) => tick(v, unit),
      },
      splitLine,
    },
    tooltip: {
      trigger: "axis",
      axisPointer: crosshair,
      formatter: (params) => {
        const item = Array.isArray(params) ? params[0] : params;
        const week = weekly[item?.dataIndex ?? 0];
        if (!week) return "";
        const [p0, p1] = [week.base?.value ?? null, week.comparison?.value ?? null];
        const partial = week.base_days < FULL_WEEK || week.comparison_days < FULL_WEEK;
        const range = (start: string, days: number) =>
          days > 0 ? period(start, addDays(start, days)) : "no days";
        return tooltipHtml({
          title: `Week ${week.index + 1}`,
          rows: [
            {
              label: `P0 · ${range(week.base_start, week.base_days)}`,
              value: p0 === null ? EMPTY : byUnit(p0, unit),
            },
            {
              label: `P1 · ${range(week.comparison_start, week.comparison_days)}`,
              value: p1 === null ? EMPTY : byUnit(p1, unit),
            },
            {
              label: "Change",
              value: p0 === null || p1 === null ? EMPTY : changeByUnit(p1 - p0, unit),
            },
          ],
          warning: partial
            ? `Incomplete week: ${week.base_days} vs ${week.comparison_days} days, do not compare.`
            : undefined,
        });
      },
    },
    // The brush is switched on by our own button, not by the icons ECharts would draw.
    toolbox: { show: false },
    brush: {
      xAxisIndex: 0,
      brushType: false,
      brushStyle: { color: color.accentTint, borderColor: color.accent, borderWidth: 1 },
      transformable: false,
      throttleType: "debounce",
      throttleDelay: 100,
      toolbox: [],
    },
    series: sides.flatMap((side, i) => {
      const point = (week: Week) => {
        const num = week[side.id];
        return num ? { value: num.value, explainKey: num.explain_key } : { value: null };
      };
      const name = names[i] ?? side.name;
      return [
        {
          type: "line" as const,
          name,
          symbol: "circle",
          symbolSize: 8,
          lineStyle: { color: side.color, width: TREND_WIDTH },
          // Only the period in question; two fills on top of each other would read as a third series.
          ...(side.id === "comparison" ? { areaStyle: fade(side.color) } : {}),
          itemStyle: { color: side.color, borderColor: color.surface, borderWidth: 1.5 },
          data: weekly.map((w) => (w[side.days] === FULL_WEEK ? point(w) : { value: null })),
        },
        // An incomplete week is a hollow point off the line: its total is not comparable.
        {
          type: "scatter" as const,
          name,
          symbolSize: 9,
          itemStyle: { color: color.surface, borderColor: side.color, borderWidth: 2 },
          data: weekly.map((w) => (w[side.days] === FULL_WEEK ? { value: null } : point(w))),
        },
      ];
    }),
  };
}

export function TrendPanel({ data }: { data: OverviewResponse }) {
  const { meta, url } = useApp();
  const [picking, setPicking] = useState(false);
  const unit = meta.metrics.find((m) => m.id === data.metric_id)?.unit ?? "";
  const option = useMemo(() => trend(data, unit), [data, unit]);
  const columns: Column<Week>[] = [
    {
      id: "week",
      header: "Week",
      sort: (w) => w.index,
      value: (w) => w.index + 1,
      format: "count",
      render: (w) => `Week ${w.index + 1}`,
    },
    {
      id: "days",
      header: "Days",
      value: (w) => `${w.base_days} vs ${w.comparison_days}`,
      render: (w) => `${w.base_days} vs ${w.comparison_days}`,
    },
    {
      id: "p0",
      header: "P0",
      align: "right",
      sort: (w) => w.base?.value ?? null,
      format: unit as CellFormat,
      render: (w) => <Num num={w.base} unit={unit} compact />,
    },
    {
      id: "p1",
      header: "P1",
      align: "right",
      sort: (w) => w.comparison?.value ?? null,
      format: unit as CellFormat,
      render: (w) => <Num num={w.comparison} unit={unit} compact />,
    },
  ];
  const partial = data.weekly.some((w) => w.base_days < FULL_WEEK || w.comparison_days < FULL_WEEK);

  return (
    <Panel
      title={`${data.metric_label} per week, P0 vs P1`}
      hint={
        picking
          ? "Drag across the chart to compare only those weeks."
          : partial
            ? "Hollow points are incomplete weeks and are not joined to the line."
            : "Both periods start at week 1."
      }
      actions={
        data.weekly.length > 1 && (
          <Button
            aria-pressed={picking}
            className={picking ? "border-accent bg-accent-tint" : ""}
            onClick={() => {
              setPicking(!picking);
            }}
          >
            <CalendarRange aria-hidden className="size-4" /> Select weeks
          </Button>
        )
      }
    >
      {data.weekly.length === 0 ? (
        <EmptyState title="No weekly data">This profile has no daily table.</EmptyState>
      ) : (
        <>
          <Chart
            option={option}
            height={320}
            label={`${data.metric_label} per week for both periods`}
            brushActive={picking}
            onBrush={(first, last) => {
              const next = periodsOfWeeks(data.weekly, first, last);
              setPicking(false);
              if (next) url.patch({ ...next });
            }}
          />
          <ChartTable
            columns={columns}
            rows={data.weekly}
            rowKey={(w) => String(w.index)}
            caption={`${data.metric_label} per week`}
            exportName="weekly"
          />
        </>
      )}
    </Panel>
  );
}
