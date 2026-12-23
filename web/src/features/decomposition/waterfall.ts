import type { DecompositionResponse, Step } from "@/api/types";
import { axisLabel, axisLine, splitLine } from "@/components/chart/axis";
import { tooltipHtml } from "@/components/chart/ChartTooltip";
import type { ChartOption, CustomSeriesOption } from "@/components/chart/echarts";
import { byUnit, percent, period, residual, tick } from "@/lib/format";
import { color } from "@/theme/tokens";

export interface Bar {
  id: string;
  label: string;
  /** `level` is P0 or P1; `step` is an effect between them. */
  kind: "level" | "step";
  from: number;
  to: number;
  explainKey: string;
}

/** P0, one floating bar per effect, P1. The bars meet because the effects add up to the change. */
export function waterfallBars(d: DecompositionResponse): Bar[] {
  const level = (id: string, label: string, num: DecompositionResponse["base_value"]): Bar => ({
    id,
    label,
    kind: "level",
    from: num.value,
    to: num.value,
    explainKey: num.explain_key,
  });
  const bars = [level("p0", "P0", d.base_value)];
  let at = d.base_value.value;
  for (const step of d.steps) {
    // An entry/exit term of exactly zero is nothing to draw.
    if (step.kind === "entry_exit" && step.value.value === 0) continue;
    const to = at + step.value.value;
    bars.push({
      id: step.id,
      label: step.label,
      kind: "step",
      from: at,
      to,
      explainKey: step.value.explain_key,
    });
    at = to;
  }
  bars.push(level("p1", "P1", d.comparison_value));
  return bars;
}

export const residualText = (d: DecompositionResponse) => residual(d.residual.value, d.unit);

/** The decomposition is exact up to float64 error (KB §4.4, target of E3). */
export const isExact = (d: DecompositionResponse) => Math.abs(d.relative_residual.value) <= 1e-9;

/** Whether any segment is zero in one of the two periods. */
export const hasEntryExit = (d: DecompositionResponse) =>
  d.segments.some((s) => s.entry_exit.value !== 0);

export type Tone = "positive" | "negative" | "neutral";

interface WaterfallOptions {
  tone: (stepId: string, value: number) => Tone;
  segmentLabel: (key: Record<string, string>) => string;
}

const TONE_COLOR: Record<Tone, string> = {
  positive: color.positive,
  negative: color.negative,
  neutral: color.lineStrong,
};

function stepTooltip(
  d: DecompositionResponse,
  step: Step,
  { tone, segmentLabel }: WaterfallOptions,
): string {
  const verdict = tone(step.id, step.value.value);
  return tooltipHtml({
    title: step.label,
    rows: [
      {
        label: "Effect",
        value: byUnit(step.value.value, d.unit, { signed: true }),
        tone: verdict === "neutral" ? undefined : verdict,
      },
      {
        label: "Share of the change",
        value: step.share_of_change ? percent(step.share_of_change.value) : "n/m",
      },
    ],
    group: {
      title: "Largest segments",
      rows: step.top_segments.map((t) => ({
        label: segmentLabel(t.segment),
        value: byUnit(t.effect.value, d.unit, { signed: true, compact: true }),
      })),
    },
    // The residual of 0.00 stands above the chart; here it matters only when it is not zero.
    warning: isExact(d) ? undefined : `${residualText(d)} of the change is not explained.`,
  });
}

function levelTooltip(d: DecompositionResponse, bar: Bar): string {
  const p = bar.id === "p0" ? d.base : d.comparison;
  return tooltipHtml({
    title: `${d.metric_label} ${bar.label}`,
    subtitle: period(p.start, p.end),
    rows: [
      { label: "Total", value: byUnit(bar.to, d.unit) },
      { label: "Per day", value: byUnit(bar.to / p.days, d.unit) },
    ],
  });
}

/** Label at the bar: three significant digits, with arrow and sign for an effect. */
function barText(bar: Bar, unit: string): string {
  if (bar.kind === "level") return byUnit(bar.to, unit, { compact: true });
  const value = bar.to - bar.from;
  const text = byUnit(value, unit, { compact: true, signed: true });
  if (!/[1-9]/.test(text)) return text;
  return `${value > 0 ? "▲" : "▼"} ${text}`;
}

/** Upper estimate of a label's width: a clipped number is worse than a label on the other side. */
const textWidth = (text: string) => text.length * 7.6;

/** The side the bar grows to, unless the label would leave the chart there. */
export function labelGoesRight(
  text: string,
  bar: { left: number; right: number; grows: boolean },
  chart: { left: number; width: number },
): boolean {
  const need = textWidth(text) + GAP;
  const fitsRight = bar.right + need <= chart.width;
  const fitsLeft = bar.left - need >= chart.left;
  return bar.grows ? fitsRight || !fitsLeft : !fitsLeft && fitsRight;
}

const GAP = 8;
const ROW = 40;
const LABEL_SPACE = 0.34;

/** `roomy` spreads the rows beside the taller tree of a composite metric. */
export function waterfallHeight(d: DecompositionResponse, roomy = false): number {
  return waterfallBars(d).length * (roomy ? 1.4 * ROW : ROW) + 40;
}

export function waterfallOption(d: DecompositionResponse, options: WaterfallOptions): ChartOption {
  const { tone } = options;
  const bars = waterfallBars(d);
  const ends = bars.flatMap((b) => [b.from, b.to]);
  const [low, high] = [Math.min(...ends), Math.max(...ends)];
  const span = high - low || Math.abs(high) || 1;

  const fillOf = (bar: Bar) => {
    if (bar.kind === "step") return TONE_COLOR[tone(bar.id, bar.to - bar.from)];
    return bar.id === "p0" ? color.basePeriod : color.accent;
  };

  const series: CustomSeriesOption = {
    type: "custom",
    clip: false,
    encode: { x: [1, 2], y: 0 },
    data: bars.map((b, i) => ({
      value: [i, b.from, b.to],
      explainKey: b.explainKey,
      stepId: b.id,
    })),
    renderItem: (params, api) => {
      const i = Number(api.value(0));
      const bar = bars[i];
      if (!bar) return null;
      const [x0 = 0, y = 0] = api.coord([bar.from, i]);
      const x1 = api.coord([bar.to, i])[0] ?? x0;
      const slot = Math.abs((api.coord([bar.to, i + 1])[1] ?? y + ROW) - y) || ROW;
      const thick = slot * 0.56;
      const plot = params.coordSys as unknown as { x: number; width: number };
      const fade = { blur: { style: { opacity: 0.25 } } };
      const level = bar.kind === "level";
      const [left, right] = [Math.min(x0, x1), Math.max(x0, x1)];
      const text = barText(bar, d.unit);
      const rightwards = labelGoesRight(
        text,
        { left, right, grows: bar.to >= bar.from },
        { left: plot.x, width: api.getWidth() },
      );
      return {
        type: "group",
        // Pointing at a row (or at its tree node) fades the others; the chart is not rebuilt.
        focus: "self",
        children: [
          // A hit area as wide as the plot, so thin bars are easy to point at.
          {
            type: "rect",
            shape: { x: plot.x, y: y - slot / 2, width: plot.width, height: slot },
            style: { fill: color.accentTint, opacity: 0 },
            emphasis: { style: { opacity: 0.7 } },
            blur: { style: { opacity: 0 } },
          },
          {
            type: "rect",
            // Levels are marks, not bars: the axis does not start at zero.
            shape: {
              x: level ? x1 - 2 : left,
              y: y - thick / 2,
              width: level ? 4 : Math.max(right - left, 2),
              height: thick,
              r: 1,
            },
            style: { fill: fillOf(bar) },
            emphasis: { style: { fill: fillOf(bar) } },
            ...fade,
          },
          ...(i < bars.length - 1
            ? [
                {
                  type: "line" as const,
                  shape: { x1, y1: y + thick / 2, x2: x1, y2: y + slot - thick / 2 },
                  style: { stroke: color.lineStrong, lineWidth: 1, lineDash: [3, 3] },
                },
              ]
            : []),
          {
            type: "text",
            x: rightwards ? right + GAP : left - GAP,
            y,
            style: {
              text,
              align: rightwards ? "left" : "right",
              verticalAlign: "middle",
              fill: color.ink,
              fontSize: 13,
              fontWeight: level ? 600 : 500,
            },
            ...fade,
          },
        ],
      };
    },
  };

  return {
    grid: { left: 128, right: 16, top: 4, bottom: 28 },
    yAxis: {
      type: "category",
      inverse: true,
      data: bars.map((b) => b.label),
      axisLabel: { ...axisLabel, color: color.ink, fontSize: 13, interval: 0 },
      axisLine: { show: false },
      axisTick: { show: false },
    },
    xAxis: {
      type: "value",
      // Room for the labels on both sides of the bars.
      min: low - span * LABEL_SPACE,
      max: high + span * LABEL_SPACE,
      axisLabel: {
        ...axisLabel,
        showMinLabel: false,
        showMaxLabel: false,
        hideOverlap: true,
        formatter: (v: number) => tick(v, d.unit),
      },
      axisLine: { ...axisLine, onZero: false },
      splitLine: { ...splitLine, showMinLine: false, showMaxLine: false },
    },
    tooltip: {
      trigger: "item",
      formatter: (params) => {
        const item = Array.isArray(params) ? params[0] : params;
        const bar = bars[item?.dataIndex ?? -1];
        if (!bar) return "";
        const step = d.steps.find((s) => s.id === bar.id);
        return step ? stepTooltip(d, step, options) : levelTooltip(d, bar);
      },
    },
    series: [series],
  };
}
