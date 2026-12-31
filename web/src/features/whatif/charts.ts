import { FAN_FIELD, type OutcomeId, TORNADO_FIELDS } from "@/api/contract";
import type { FanPoint, Num, TornadoRow, WhatIfResponse } from "@/api/types";
import { axisLabel, axisLine, crosshair, splitLine, TREND_WIDTH } from "@/components/chart/axis";
import { tooltipHtml } from "@/components/chart/ChartTooltip";
import type {
  BarSeriesOption,
  ChartOption,
  CustomSeriesOption,
  LineSeriesOption,
} from "@/components/chart/echarts";
import { byUnit, month, percent, probability, tick } from "@/lib/format";
import { color } from "@/theme/tokens";
import { hatchSegments, pathOf } from "./surface";

const money = (v: number) => byUnit(v, "money", { compact: true });
const signed = (v: number) => byUnit(v, "money", { compact: true, signed: true });
const at = (point: FanPoint, q: string) => point.level[q]?.value ?? 0;
const item = (num: Num | undefined) =>
  num ? { value: num.value, explainKey: num.explain_key } : { value: null };

export function fanOption(
  data: WhatIfResponse,
  outcome: OutcomeId,
  label: string,
  /** False when no lever moved, or when every draw gives the same change. */
  chance: boolean,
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
    lineStyle: { color: color.accent, width: TREND_WIDTH },
    itemStyle: { color: color.accent, borderColor: color.surface, borderWidth: 1.5 },
    data: points.map((p) => item(p.level["0.5"])),
  };
  const baseline: LineSeriesOption = {
    type: "line",
    name: "Baseline",
    symbol: "circle",
    symbolSize: 6,
    lineStyle: { color: color.basePeriod, width: TREND_WIDTH, type: "dashed" },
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
          title: month(p.month),
          subtitle: label,
          rows: [
            { label: "Median", value: money(at(p, "0.5")) },
            { label: "50% interval", value: `${money(at(p, "0.25"))} to ${money(at(p, "0.75"))}` },
            {
              label: "95% interval",
              value: `${money(at(p, "0.025"))} to ${money(at(p, "0.975"))}`,
            },
            { label: `Baseline (${month(p.baseline_month)})`, value: money(p.baseline.value) },
            // One and the same Δ in every draw has no chance to state: "> 99.9%" would mislead.
            ...(chance
              ? [
                  {
                    label: "P(Δ > 0)",
                    value: probability(p.probability_positive.value, data.n_draws),
                  },
                ]
              : []),
          ],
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

export const leverName = (row: TornadoRow, key: string) =>
  row.key === "*" ? row.lever_label : `${row.lever_label} · ${key}`;

/** Levers of one outcome, the strongest first; levers without any effect on it are left out. */
export function tornadoBars(
  data: WhatIfResponse,
  outcome: OutcomeId,
  keyLabel: (lever: string, key: string) => string,
): TornadoBar[] {
  const [lowField, highField] = TORNADO_FIELDS[outcome];
  const reach = (b: TornadoBar) => Math.max(Math.abs(b.low.value), Math.abs(b.high.value));
  return data.tornado
    .flatMap((row): TornadoBar[] => {
      const [low, high] = [row[lowField], row[highField]];
      if (!low || !high) return [];
      return [
        {
          row,
          name: leverName(row, keyLabel(row.lever, row.key)),
          low,
          high,
        },
      ];
    })
    .filter((b) => reach(b) > 0)
    .sort((a, b) => reach(b) - reach(a));
}

export const TORNADO_ROW = 30;
const BAR = 14;

/** Stands after the name of a bar whose size the data do not support; explained under the chart. */
export const MARK = "†";
/** Opacity (hex) of the fill of such a bar, inside an outline of the full colour. */
const PALE = "26";
/** Direction of the lever, not a verdict: a rise of one lever can be good and of another bad. */
const SIDES = { low: color.basePeriod, high: color.accent };

/**
 * The hatching of the map (a cross: reaction not measured) over the bars that the API marks, in the
 * colour of the bar, so that it stays paler than the measured ones. A bar is a box from 0 to its
 * value.
 */
function hatching(bars: TornadoBar[]): CustomSeriesOption {
  const boxes = bars.flatMap((b, i) =>
    b.row.unmeasured
      ? (["low", "high"] as const).map((side) => ({ value: [b[side].value, i], side }))
      : [],
  );
  return {
    type: "custom",
    name: "Not measured",
    silent: true,
    z: 3,
    data: boxes.map(({ value }) => value),
    encode: { x: 0, y: 1 },
    renderItem: (params, api) => {
      const [end = 0, y = 0] = api.coord([api.value(0), api.value(1)]);
      const [zero = 0] = api.coord([0, api.value(1)]);
      const width = Math.abs(end - zero);
      const box = boxes[params.dataIndex];
      if (!box || width < 1) return null;
      const lines = hatchSegments(width, BAR, "cross", 5);
      return {
        type: "path",
        silent: true,
        shape: { pathData: pathOf(lines, Math.min(end, zero), y - BAR / 2) },
        style: { fill: "none", stroke: SIDES[box.side], lineWidth: 1 },
      };
    },
  };
}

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
  const side = (id: "low" | "high"): BarSeriesOption => ({
    type: "bar",
    name: `Lever ${names[id]}`,
    barWidth: BAR,
    barGap: "-100%",
    itemStyle: { color: SIDES[id] },
    data: bars.map((b) => ({
      ...item(b[id]),
      ...(b.row.unmeasured
        ? { itemStyle: { color: `${SIDES[id]}${PALE}`, borderColor: SIDES[id], borderWidth: 1 } }
        : {}),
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
    legend: {
      top: 0,
      left: 0,
      icon: "rect",
      itemWidth: 12,
      itemHeight: 8,
      selectedMode: false,
      // The hatching has its own line under the chart.
      data: [`Lever ${names.low}`, `Lever ${names.high}`],
    },
    yAxis: {
      type: "category",
      inverse: true,
      data: bars.map((b) => (b.row.unmeasured ? `${b.name} ${MARK}` : b.name)),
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
            { label: `Δ ${label} at ${names.low}`, value: signed(b.low.value) },
            { label: `Δ ${label} at ${names.high}`, value: signed(b.high.value) },
            { label: "Rank by effect", value: `${at + 1} of ${total}` },
          ],
          warning: b.row.notice ?? undefined,
        });
      },
    },
    series: [side("low"), side("high"), hatching(bars)],
  };
}
