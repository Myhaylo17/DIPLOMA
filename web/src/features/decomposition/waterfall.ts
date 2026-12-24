import type { DecompositionResponse, Step } from "@/api/types";
import { tooltipHtml } from "@/components/chart/ChartTooltip";
import type { ChartOption } from "@/components/chart/echarts";
import { type Bar, barsHeight, floatingBars, type Tone } from "@/components/chart/waterfall";
import { byUnit, percent, period, residual } from "@/lib/format";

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

interface WaterfallOptions {
  tone: (stepId: string, value: number) => Tone;
  segmentLabel: (key: Record<string, string>) => string;
}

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

/** `roomy` spreads the rows beside the taller tree of a composite metric. */
export const waterfallHeight = (d: DecompositionResponse, roomy = false): number =>
  barsHeight(waterfallBars(d).length, roomy);

export function waterfallOption(d: DecompositionResponse, options: WaterfallOptions): ChartOption {
  return floatingBars({
    bars: waterfallBars(d),
    unit: d.unit,
    tone: (bar) => options.tone(bar.id, bar.to - bar.from),
    tooltip: (bar) => {
      const step = d.steps.find((s) => s.id === bar.id);
      return step ? stepTooltip(d, step, options) : levelTooltip(d, bar);
    },
  });
}
