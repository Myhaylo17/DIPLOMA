import type { BacktestMonth, BacktestOutcome, Num } from "@/api/types";
import { axisLabel, axisLine, crosshair, splitLine } from "@/components/chart/axis";
import { tooltipHtml } from "@/components/chart/ChartTooltip";
import type {
  ChartOption,
  LineSeriesOption,
  ScatterSeriesOption,
} from "@/components/chart/echarts";
import { type Bar, barsHeight, floatingBars } from "@/components/chart/waterfall";
import { byUnit, month, percent } from "@/lib/format";
import { color } from "@/theme/tokens";

export const FORECAST = "Forecast";
export const ACTUAL = "Actual";
const BAND = "90 % interval";
const OUTSIDE = "Actual outside the interval";

export type Position = "inside" | "above" | "below";

/** Where the actual value of a month fell against the interval, from the API's own flag. */
export const positionOf = (m: BacktestMonth): Position => {
  if (m.inside) return "inside";
  return m.actual.value > m.high.value ? "above" : "below";
};

export const POSITION_TEXT: Record<Position, string> = {
  inside: "Inside",
  above: "▲ Above the interval",
  below: "▼ Below the interval",
};

const money = (v: number) => byUnit(v, "money", { compact: true });
const signed = (v: number) => byUnit(v, "money", { compact: true, signed: true });
const item = (num: Num) => ({ value: num.value, explainKey: num.explain_key });

/** Months of one outcome: forecast, the 90 % interval as a band, actual with its misses marked. */
export function monthsOption(months: BacktestMonth[], label: string): ChartOption {
  const names = months.map((m) => month(m.month));
  const shared = { type: "line", stack: BAND, stackStrategy: "all", symbol: "none" } as const;
  const band: LineSeriesOption[] = [
    {
      ...shared,
      name: `${BAND} low`,
      lineStyle: { opacity: 0 },
      silent: true,
      data: months.map((m) => m.low.value),
    },
    {
      ...shared,
      name: BAND,
      lineStyle: { opacity: 0 },
      silent: true,
      itemStyle: { color: color.accent, opacity: 0.3 },
      areaStyle: { color: color.accent, opacity: 0.16 },
      data: months.map((m) => m.high.value - m.low.value),
    },
  ];
  const forecast: LineSeriesOption = {
    type: "line",
    name: FORECAST,
    symbol: "emptyCircle",
    symbolSize: 7,
    lineStyle: { color: color.accent, width: 2 },
    itemStyle: { color: color.accent, borderWidth: 1.5 },
    data: months.map((m) => item(m.predicted)),
  };
  const actual: LineSeriesOption = {
    type: "line",
    name: ACTUAL,
    symbol: "circle",
    symbolSize: 7,
    lineStyle: { color: color.ink, width: 2 },
    itemStyle: { color: color.ink, borderColor: color.surface, borderWidth: 1.5 },
    // A miss is drawn by the series below; the plain marker would sit under it.
    data: months.map((m) => ({
      ...item(m.actual),
      ...(m.inside ? {} : { symbol: "none" }),
    })),
  };
  const outside: ScatterSeriesOption = {
    type: "scatter",
    name: OUTSIDE,
    symbol: "triangle",
    symbolSize: 13,
    z: 5,
    itemStyle: { color: color.ink, borderColor: color.surface, borderWidth: 1.5 },
    data: months.flatMap((m, i) =>
      m.inside
        ? []
        : [
            {
              value: [names[i] ?? "", m.actual.value],
              symbolRotate: positionOf(m) === "below" ? 180 : 0,
              explainKey: m.actual.explain_key,
            },
          ],
    ),
  };

  return {
    grid: { left: 64, right: 16, top: 44, bottom: 28 },
    legend: {
      top: 0,
      left: 0,
      itemWidth: 14,
      itemHeight: 8,
      selectedMode: false,
      data: [
        { name: FORECAST, icon: "emptyCircle" },
        { name: BAND, icon: "rect" },
        { name: ACTUAL, icon: "circle" },
        { name: OUTSIDE, icon: "triangle" },
      ],
    },
    xAxis: {
      type: "category",
      boundaryGap: false,
      data: names,
      axisLabel,
      axisLine: { ...axisLine, onZero: false },
      axisTick: { show: false },
    },
    yAxis: {
      type: "value",
      // Not from zero: the months are close to each other, and the axis says so in the panel.
      scale: true,
      axisLabel: { ...axisLabel, formatter: (v: number) => byUnit(v, "money", { compact: true }) },
      splitLine,
    },
    tooltip: {
      trigger: "axis",
      axisPointer: crosshair,
      formatter: (params) => {
        const list = Array.isArray(params) ? params : [params];
        // The scatter series counts only the missed months, so its index is not the month's.
        const hit = list.find((p) => p.seriesName === FORECAST) ?? list[0];
        const m = months[hit?.dataIndex ?? -1];
        if (!m) return "";
        return tooltipHtml({
          title: month(m.month),
          subtitle: label,
          rows: [
            { label: FORECAST, value: money(m.predicted.value) },
            { label: ACTUAL, value: money(m.actual.value) },
            { label: "Error", value: signed(m.actual.value - m.predicted.value) },
            { label: BAND, value: `${money(m.low.value)} to ${money(m.high.value)}` },
            { label: "Against the interval", value: POSITION_TEXT[positionOf(m)] },
          ],
        });
      },
    },
    series: [...band, forecast, actual, outside],
  };
}

/** Forecast, one bar per term of the error, actual: the bars meet when the terms add up. */
export function attributionBars(outcome: BacktestOutcome): Bar[] {
  const level = (id: string, label: string, num: Num): Bar => ({
    id,
    label,
    kind: "level",
    from: num.value,
    to: num.value,
    explainKey: num.explain_key,
  });
  const bars = [level("forecast", FORECAST, outcome.predicted)];
  let at = outcome.predicted.value;
  for (const term of outcome.terms) {
    // Entry and exit is listed only when it is not zero; one that rounds to nothing is no bar.
    if (term.id === "entry_exit" && term.value.value === 0) continue;
    const to = at + term.value.value;
    bars.push({
      id: term.id,
      label: term.label,
      kind: "step",
      from: at,
      to,
      explainKey: term.value.explain_key,
    });
    at = to;
  }
  bars.push(level("actual", ACTUAL, outcome.actual));
  return bars;
}

export const attributionHeight = (outcome: BacktestOutcome) =>
  barsHeight(attributionBars(outcome).length);

/**
 * Tone: neutral. The miss of a forecast is neither a gain nor a loss of the business, so the bars
 * are grey and carry direction by arrow, sign and position; a green or red bar would grade the
 * model by the sign of its error.
 */
export function attributionOption(outcome: BacktestOutcome): ChartOption {
  const bars = attributionBars(outcome);
  return floatingBars({
    bars,
    unit: "money",
    tone: () => "neutral",
    tooltip: (bar) => {
      if (bar.kind === "level") {
        const first = bar.id === "forecast";
        return tooltipHtml({
          title: bar.label,
          rows: [
            { label: "Value", value: byUnit(bar.to, "money") },
            first
              ? { label: "Base period", value: byUnit(outcome.base.value, "money") }
              : { label: "Error", value: byUnit(outcome.error.value, "money", { signed: true }) },
          ],
        });
      }
      const value = bar.to - bar.from;
      return tooltipHtml({
        title: bar.label,
        rows: [
          { label: "Effect on the error", value: byUnit(value, "money", { signed: true }) },
          {
            label: "Share of the error",
            value:
              outcome.error.value === 0
                ? "n/m"
                : percent(value / outcome.error.value, { digits: 0 }),
          },
          { label: "Running total", value: byUnit(bar.to, "money") },
        ],
      });
    },
  });
}
