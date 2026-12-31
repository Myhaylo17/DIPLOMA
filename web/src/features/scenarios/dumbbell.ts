import { axisLabel, axisLine, splitLine } from "@/components/chart/axis";
import { tooltipHtml } from "@/components/chart/ChartTooltip";
import type { ChartOption, CustomSeriesOption } from "@/components/chart/echarts";
import { byUnit, probability, tick } from "@/lib/format";
import { color } from "@/theme/tokens";
import type { Spread } from "./compare";

export const DUMBBELL_ROW = 52;

export interface DumbbellRow {
  name: string;
  spread: Spread;
  /** Stored on another data version: its numbers cannot be explained any more. */
  stale: boolean;
  draws: number;
}

const signed = (v: number) => byUnit(v, "money", { compact: true, signed: true });

/**
 * P5 – median – P95 of the change per scenario. The first row is the baseline itself, a point on
 * the zero line: everything left of it loses against doing nothing.
 */
export function dumbbellOption(rows: DumbbellRow[], outcomeLabel: string): ChartOption {
  const names = ["Baseline", ...rows.map((r) => r.name)];
  const series: CustomSeriesOption = {
    type: "custom",
    name: outcomeLabel,
    encode: { x: [0, 1, 2], y: 3 },
    data: [
      { value: [0, 0, 0, 0] },
      ...rows.map((r, i) => ({
        value: [r.spread.low.value, r.spread.median.value, r.spread.high.value, i + 1],
        ...(r.stale ? {} : { explainKey: r.spread.median.explain_key }),
      })),
    ],
    renderItem: (params, api) => {
      const row = api.value(3) as number;
      const [low = 0, y = 0] = api.coord([api.value(0), row]);
      const [median = 0] = api.coord([api.value(1), row]);
      const [high = 0] = api.coord([api.value(2), row]);
      const baseline = params.dataIndex === 0;
      const fill = baseline ? color.basePeriod : color.accent;
      const cap = (x: number) => ({
        type: "line" as const,
        shape: { x1: x, y1: y - 7, x2: x, y2: y + 7 },
        style: { stroke: fill, lineWidth: 2 },
      });
      return {
        type: "group",
        children: [
          ...(baseline
            ? []
            : [
                {
                  type: "rect" as const,
                  shape: { x: low, y: y - 3, width: Math.max(high - low, 1), height: 6 },
                  style: { fill, opacity: 0.35 },
                },
                cap(low),
                cap(high),
              ]),
          {
            type: "circle",
            shape: { cx: median, cy: y, r: 6 },
            style: { fill, stroke: color.surface, lineWidth: 1.5 },
          },
        ],
      };
    },
    markLine: {
      silent: true,
      symbol: "none",
      animation: false,
      lineStyle: { color: color.ink, type: "dashed", width: 1 },
      // At the top: at the bottom it would sit on the zero of the axis.
      label: { formatter: "Δ 0", position: "start", color: color.inkMuted, fontSize: 12 },
      data: [{ xAxis: 0 }],
    },
  };
  return {
    grid: { left: 188, right: 24, top: 24, bottom: 28 },
    yAxis: {
      type: "category",
      inverse: true,
      data: names,
      axisLabel: {
        ...axisLabel,
        color: color.ink,
        interval: 0,
        width: 176,
        overflow: "truncate",
      },
      axisLine: { show: false },
      axisTick: { show: false },
    },
    xAxis: {
      type: "value",
      // The zero line is the point of the chart, so it is always inside the axis.
      min: (range: { min: number; max: number }) =>
        Math.min(0, range.min) - (Math.max(0, range.max) - Math.min(0, range.min)) * 0.08,
      max: (range: { min: number; max: number }) =>
        Math.max(0, range.max) + (Math.max(0, range.max) - Math.min(0, range.min)) * 0.08,
      axisLabel: {
        ...axisLabel,
        showMinLabel: false,
        showMaxLabel: false,
        hideOverlap: true,
        formatter: (v: number) => tick(v, "money"),
      },
      axisLine,
      splitLine: { ...splitLine, showMinLine: false, showMaxLine: false },
    },
    tooltip: {
      trigger: "item",
      formatter: (params) => {
        const item = Array.isArray(params) ? params[0] : params;
        const r = rows[(item?.dataIndex ?? 0) - 1];
        if (!r) return "";
        return tooltipHtml({
          title: r.name,
          subtitle: `Δ ${outcomeLabel} against its baseline`,
          rows: [
            { label: "Median", value: signed(r.spread.median.value) },
            { label: "P5", value: signed(r.spread.low.value) },
            { label: "P95", value: signed(r.spread.high.value) },
            ...(r.spread.probability
              ? [{ label: "P(Δ > 0)", value: probability(r.spread.probability.value, r.draws) }]
              : []),
          ],
          warning: r.stale ? "Saved on older data." : undefined,
        });
      },
    },
    series: [series],
  };
}
