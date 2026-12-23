import type { CompareResponse, Num } from "@/api/types";
import { axisLabel, axisLine, splitLine } from "@/components/chart/axis";
import { tooltipHtml } from "@/components/chart/ChartTooltip";
import type { BarSeriesOption, ChartOption } from "@/components/chart/echarts";
import { byUnit, month, multiplier, percent, scientific, tick } from "@/lib/format";
import { color } from "@/theme/tokens";
import type { PlantedEvent } from "./payload";

/** Everything below is drawn at the floor: a logarithmic axis has no zero (A-038). */
export const FLOOR = 1e-12;
const AXIS_MIN = 1e-13;
export const TOLERANCE = 1e-9;

export const smallText = (value: number) => (value === 0 ? "0 (exact)" : scientific(value));

/** A ratio to |P0| + |P1|, the scale the engine uses; from ten on `×1,194` says more than 1.2e3. */
export const ratioText = (value: number) =>
  value >= 10 ? `${multiplier(value)} of P0 + P1` : smallText(value);

/** The two ways a method can fail: it leaves a residual, or it depends on the factor order. */
export type Failure = "residual" | "order";

export function failuresOf(m: { relative_residual: Num; order_spread: Num }): Failure[] {
  return [
    ...(Math.abs(m.relative_residual.value) > TOLERANCE ? (["residual"] as const) : []),
    ...(Math.abs(m.order_spread.value) > TOLERANCE ? (["order"] as const) : []),
  ];
}

/** Residual and order spread of every method on one logarithmic scale; shorter is better. */
export function precisionOption(data: CompareResponse): ChartOption {
  const { methods } = data;
  const bar = (name: string, fill: string, pick: (m: (typeof methods)[number]) => Num) => {
    const series: BarSeriesOption = {
      type: "bar",
      name,
      barWidth: 11,
      barGap: "25%",
      itemStyle: { color: fill, borderRadius: [0, 2, 2, 0] },
      data: methods.map((m) => {
        const num = pick(m);
        const size = Math.abs(num.value);
        return {
          value: Math.max(size, FLOOR),
          explainKey: num.explain_key,
          label: {
            show: true,
            position: "right" as const,
            formatter: smallText(size),
            color: color.ink,
            fontSize: 12,
          },
        };
      }),
    };
    return series;
  };
  const residual = bar("Relative residual", color.accent, (m) => m.relative_residual);
  const spread = bar("Spread over factor orders", color.basePeriod, (m) => m.order_spread);

  return {
    grid: { left: 176, right: 76, top: 48, bottom: 28 },
    legend: { top: 0, left: 0, icon: "rect", itemWidth: 12, itemHeight: 8, selectedMode: false },
    yAxis: {
      type: "category",
      inverse: true,
      data: methods.map((m) => m.label),
      axisLabel: { ...axisLabel, color: color.ink, interval: 0 },
      axisLine,
      axisTick: { show: false },
    },
    xAxis: {
      type: "log",
      min: AXIS_MIN,
      // Bars grow from the left edge; by default they would start at 1 and show precision upside down.
      startValue: AXIS_MIN,
      max: 1,
      axisLabel: {
        ...axisLabel,
        formatter: (v: number) => scientific(v).replace(".0e", "e"),
        hideOverlap: true,
      },
      splitLine,
    },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow" },
      formatter: (params) => {
        const first = Array.isArray(params) ? params[0] : params;
        const m = methods[first?.dataIndex ?? -1];
        if (!m) return "";
        const [r, s] = [Math.abs(m.relative_residual.value), Math.abs(m.order_spread.value)];
        return tooltipHtml({
          title: m.label,
          rows: [
            { label: "Relative residual", value: smallText(r) },
            {
              label: "Residual",
              value: byUnit(Math.abs(m.residual.value), "money"),
            },
            { label: `Spread over ${m.permutations} orders`, value: smallText(s) },
          ],
          source: m.formula,
          trust:
            Math.min(r, s) < FLOOR
              ? "computed live; bars below 1e−12 are drawn at 1e−12"
              : "computed live on the selected periods",
        });
      },
    },
    series: [
      {
        ...residual,
        markLine: {
          silent: true,
          symbol: "none",
          precision: 12, // the default of 2 rounds the target to zero
          lineStyle: { color: color.ink, type: "dashed", width: 1 },
          label: {
            formatter: "Target 1e−9",
            position: "start",
            color: color.inkMuted,
            fontSize: 12,
          },
          data: [{ xAxis: TOLERANCE }],
        },
      },
      spread,
    ],
  };
}

/** Planted against found effect per event (E1). */
export function eventsOption(
  events: PlantedEvent[],
  target: number,
  labelOf: (e: PlantedEvent) => string,
): ChartOption {
  const bar = (name: string, fill: string, pick: (e: PlantedEvent) => number): BarSeriesOption => ({
    type: "bar",
    name,
    barWidth: 12,
    barGap: "20%",
    itemStyle: { color: fill },
    data: events.map((e) => ({
      value: pick(e),
      label: {
        show: true,
        position: pick(e) < 0 ? ("left" as const) : ("right" as const),
        formatter: byUnit(pick(e), "money", { compact: true, signed: true }),
        color: color.ink,
        fontSize: 12,
      },
    })),
  });
  const ends = events.flatMap((e) => [e.planted, e.found]);
  const [low, high] = [Math.min(0, ...ends), Math.max(0, ...ends)];
  const room = (high - low) * 0.18;
  return {
    grid: { left: 176, right: 12, top: 32, bottom: 28 },
    legend: { top: 0, left: 0, icon: "rect", itemWidth: 12, itemHeight: 8, selectedMode: false },
    yAxis: {
      type: "category",
      inverse: true,
      data: events.map(labelOf),
      axisLabel: { ...axisLabel, color: color.ink, interval: 0 },
      axisLine: { show: false },
      axisTick: { show: false },
    },
    xAxis: {
      type: "value",
      min: low < 0 ? low - room : 0,
      max: high + room,
      axisLabel: {
        ...axisLabel,
        showMinLabel: false,
        showMaxLabel: false,
        hideOverlap: true,
        formatter: (v: number) => tick(v, "money"),
      },
      splitLine: { ...splitLine, showMinLine: false, showMaxLine: false },
    },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow" },
      formatter: (params) => {
        const first = Array.isArray(params) ? params[0] : params;
        const e = events[first?.dataIndex ?? -1];
        if (!e) return "";
        return tooltipHtml({
          title: `${labelOf(e)}, ${month(e.base)} → ${month(e.comparison)}`,
          rows: [
            { label: "Planted", value: byUnit(e.planted, "money", { signed: true }) },
            { label: "Found", value: byUnit(e.found, "money", { signed: true }) },
            { label: "Error, share of the total change", value: percent(e.error) },
            { label: "Error, share of the effect", value: percent(e.errorVsEffect) },
          ],
          source: "planted: decomposition of the generator's noise-free model",
          trust: e.withinTarget
            ? `inside the ${percent(target, { digits: 0 })} target`
            : `outside the ${percent(target, { digits: 0 })} target`,
        });
      },
    },
    series: [
      bar("Planted", color.basePeriod, (e) => e.planted),
      bar("Found", color.accent, (e) => e.found),
    ],
  };
}
