import { FAN_FIELD, type OutcomeId, TORNADO_FIELDS } from "@/api/contract";
import type { FanPoint, Num, TornadoRow, WhatIfResponse } from "@/api/types";
import { axisLabel, axisLine, crosshair, splitLine } from "@/components/chart/axis";
import { tooltipHtml } from "@/components/chart/ChartTooltip";
import type { BarSeriesOption, ChartOption, LineSeriesOption } from "@/components/chart/echarts";
import { byUnit, month, percent, probability, tick } from "@/lib/format";
import { color } from "@/theme/tokens";

const money = (v: number) => byUnit(v, "money", { compact: true });
const signed = (v: number) => byUnit(v, "money", { compact: true, signed: true });
const at = (point: FanPoint, q: string) => point.level[q]?.value ?? 0;
const item = (num: Num | undefined) =>
  num ? { value: num.value, explainKey: num.explain_key } : { value: null };

export const TRUST_NOTE = "conditional on the model and its data, not a guarantee";

export function fanOption(
  data: WhatIfResponse,
  outcome: OutcomeId,
  label: string,
  moved: boolean,
): ChartOption {
  const points = data[FAN_FIELD[outcome]] ?? [];

  /** A band is an invisible line at its lower edge with the width stacked on top of it. */
  const band = (name: string, low: string, high: string, opacity: number): LineSeriesOption[] => {
    const shared = {
      type: "line",
      stack: name,
      // Levels can be below zero, so values of either sign share one stack.
      stackStrategy: "all",
      symbol: "none",
      lineStyle: { opacity: 0 },
      silent: true,
    } as const;
    return [
      { ...shared, name: `${name} low`, data: points.map((p) => at(p, low)) },
      {
        ...shared,
        name,
        itemStyle: { color: color.accent, opacity: opacity + 0.15 },
        areaStyle: { color: color.accent, opacity },
        data: points.map((p) => at(p, high) - at(p, low)),
      },
    ];
  };

  const median: LineSeriesOption = {
    type: "line",
    name: "Median",
    symbol: "circle",
    symbolSize: 8,
    lineStyle: { color: color.accent, width: 2 },
    itemStyle: { color: color.accent, borderColor: color.surface, borderWidth: 1.5 },
    data: points.map((p) => item(p.level["0.5"])),
  };
  const baseline: LineSeriesOption = {
    type: "line",
    name: "Baseline",
    symbol: "circle",
    symbolSize: 6,
    lineStyle: { color: color.basePeriod, width: 2, type: "dashed" },
    itemStyle: { color: color.basePeriod },
    data: points.map((p) => item(p.baseline)),
  };

  return {
    grid: { left: 64, right: 16, top: 40, bottom: 28 },
    legend: {
      top: 0,
      left: 0,
      itemWidth: 14,
      itemHeight: 8,
      data: [
        { name: "Median", icon: "circle" },
        { name: "50% interval", icon: "rect" },
        { name: "95% interval", icon: "rect" },
        { name: "Baseline", icon: "circle" },
      ],
      selectedMode: false,
    },
    xAxis: {
      type: "category",
      boundaryGap: false,
      data: points.map((p) => month(p.month)),
      axisLabel,
      axisLine: { ...axisLine, onZero: false },
      axisTick: { show: false },
    },
    yAxis: {
      type: "value",
      scale: true,
      axisLabel: {
        ...axisLabel,
        formatter: (v: number) => tick(v, "money"),
      },
      splitLine,
    },
    tooltip: {
      trigger: "axis",
      axisPointer: crosshair,
      formatter: (params) => {
        const first = Array.isArray(params) ? params[0] : params;
        const p = points[first?.dataIndex ?? -1];
        if (!p) return "";
        return tooltipHtml({
          title: `${label}, ${month(p.month)}`,
          rows: [
            { label: "Median", value: money(at(p, "0.5")) },
            { label: "50% interval", value: `${money(at(p, "0.25"))} to ${money(at(p, "0.75"))}` },
            {
              label: "95% interval",
              value: `${money(at(p, "0.025"))} to ${money(at(p, "0.975"))}`,
            },
            { label: `Baseline (${month(p.baseline_month)})`, value: money(p.baseline.value) },
            // Without a lever Δ is zero in every draw, and "< 0.1%" would read as a warning.
            ...(moved
              ? [
                  {
                    label: "P(Δ > 0)",
                    value: probability(p.probability_positive.value, data.n_draws),
                  },
                ]
              : []),
          ],
          source: `${data.n_draws} Monte Carlo draws on the same month a year earlier`,
          trust: TRUST_NOTE,
        });
      },
    },
    series: [
      ...band("95% interval", "0.025", "0.975", 0.14),
      ...band("50% interval", "0.25", "0.75", 0.24),
      baseline,
      median,
    ],
  };
}

export interface TornadoBar {
  row: TornadoRow;
  name: string;
  low: Num;
  high: Num;
}

/** Levers of one outcome, the strongest first; levers without any effect on it are left out. */
export function tornadoBars(data: WhatIfResponse, outcome: OutcomeId): TornadoBar[] {
  const [lowField, highField] = TORNADO_FIELDS[outcome];
  const reach = (b: TornadoBar) => Math.max(Math.abs(b.low.value), Math.abs(b.high.value));
  return data.tornado
    .flatMap((row): TornadoBar[] => {
      const [low, high] = [row[lowField], row[highField]];
      if (!low || !high) return [];
      return [
        {
          row,
          name: row.key === "*" ? row.lever_label : `${row.lever_label} · ${row.key}`,
          low,
          high,
        },
      ];
    })
    .filter((b) => reach(b) > 0)
    .sort((a, b) => reach(b) - reach(a));
}

export const TORNADO_ROW = 30;

/** `total` counts all ranked levers, also those that are not drawn. */
export function tornadoOption(
  bars: TornadoBar[],
  step: number,
  label: string,
  total: number,
): ChartOption {
  const names = {
    low: percent(-step, { digits: 0, signed: true }),
    high: percent(step, { digits: 0, signed: true }),
  };
  // Direction of the lever, not a verdict: a rise of one lever can be good and of another bad.
  const side = (id: "low" | "high", fill: string): BarSeriesOption => ({
    type: "bar",
    name: `Lever ${names[id]}`,
    barWidth: 14,
    barGap: "-100%",
    itemStyle: { color: fill },
    data: bars.map((b) => ({
      ...item(b[id]),
      label: {
        show: true,
        position: b[id].value < 0 ? ("left" as const) : ("right" as const),
        formatter: signed(b[id].value),
        color: color.ink,
        fontSize: 12,
      },
    })),
  });
  const reach = Math.max(
    ...bars.flatMap((b) => [Math.abs(b.low.value), Math.abs(b.high.value)]),
    1,
  );

  return {
    grid: { left: 168, right: 12, top: 32, bottom: 8 },
    legend: { top: 0, left: 0, icon: "rect", itemWidth: 12, itemHeight: 8, selectedMode: false },
    yAxis: {
      type: "category",
      inverse: true,
      data: bars.map((b) => b.name),
      axisLabel: { ...axisLabel, color: color.ink, interval: 0 },
      axisLine: { show: false },
      axisTick: { show: false },
    },
    // Symmetric, with room for the labels at the ends.
    xAxis: {
      type: "value",
      min: -reach * 1.4,
      max: reach * 1.4,
      axisLabel: { show: false },
      splitLine: { show: false },
    },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow" },
      formatter: (params) => {
        const first = Array.isArray(params) ? params[0] : params;
        const at = first?.dataIndex ?? -1;
        const b = bars[at];
        if (!b) return "";
        return tooltipHtml({
          title: b.name,
          rows: [
            { label: `Lever ${names.low}`, value: signed(b.low.value) },
            { label: `Lever ${names.high}`, value: signed(b.high.value) },
            { label: "Rank by effect", value: `${at + 1} of ${total}` },
          ],
          source: `Δ ${label} when only this lever moves from the baseline`,
          trust: "point estimate without an interval; compare the order, not the exact amounts",
        });
      },
    },
    series: [side("low", color.basePeriod), side("high", color.accent)],
  };
}
