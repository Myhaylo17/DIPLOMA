import type { BridgeResponse, BridgeStep } from "@/api/types";
import { axisLabel, axisLine, splitLine } from "@/components/chart/axis";
import { tooltipHtml } from "@/components/chart/ChartTooltip";
import type { BarSeriesOption, ChartOption, ScatterSeriesOption } from "@/components/chart/echarts";
import { byUnit, month, tick } from "@/lib/format";
import { color, seriesColors } from "@/theme/tokens";

/** One coloured part of the bars: a factor or the entry/exit term. */
export interface BridgePart {
  id: string;
  label: string;
  color: string;
  of: (step: BridgeStep) => number;
}

const LARGEST = 4;

/**
 * The parts of a step in the order of the metric. A factor keeps its colour in every metric, because
 * the colour comes from its place in the profile's list. Entry/exit is grey: it is not a factor.
 */
export function bridgeParts(d: BridgeResponse, factorOrder: string[]): BridgePart[] {
  const parts = d.factors.map((f): BridgePart => ({
    id: f.id,
    label: f.label,
    color: seriesColors[factorOrder.indexOf(f.id)] ?? color.ink,
    of: (s) => s.effects[f.id]?.value ?? 0,
  }));
  if (d.steps.some((s) => s.entry_exit.value !== 0)) {
    parts.push({
      id: "entry_exit",
      label: "Entry/Exit",
      color: color.basePeriod,
      of: (s) => s.entry_exit.value,
    });
  }
  return parts;
}

/** The step whose residual is largest: if it is nothing, all of them are. */
export function worstResidual(d: BridgeResponse): BridgeStep["residual"] | undefined {
  return d.steps
    .map((s) => s.residual)
    .reduce<BridgeStep["residual"] | undefined>(
      (worst, r) => (!worst || Math.abs(r.value) > Math.abs(worst.value) ? r : worst),
      undefined,
    );
}

/** Stacked effects per month, rises above zero and falls below, with a marker for their sum. */
export function bridgeOption(d: BridgeResponse, parts: BridgePart[]): ChartOption {
  const bars = parts.map((p): BarSeriesOption => ({
    type: "bar",
    name: p.label,
    stack: "effects",
    barMaxWidth: 36,
    cursor: "pointer",
    itemStyle: { color: p.color, borderColor: color.surface, borderWidth: 1 },
    data: d.steps.map((s) => p.of(s)),
  }));
  const net: ScatterSeriesOption = {
    type: "scatter",
    name: "Net change",
    symbol: "diamond",
    symbolSize: 11,
    z: 5,
    cursor: "pointer",
    itemStyle: { color: color.ink, borderColor: color.surface, borderWidth: 1.5 },
    data: d.steps.map((s) => s.change.value),
  };
  return {
    grid: { left: 72, right: 16, top: 40, bottom: 28 },
    legend: { top: 0, left: 0, itemWidth: 12, itemHeight: 8, selectedMode: false },
    xAxis: {
      type: "category",
      data: d.steps.map((s) => month(s.comparison.start)),
      axisLabel: { ...axisLabel, hideOverlap: true },
      axisLine: { ...axisLine, onZero: true },
      axisTick: { show: false },
    },
    yAxis: {
      type: "value",
      axisLabel: { ...axisLabel, formatter: (v: number) => tick(v, d.unit) },
      splitLine,
    },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow" },
      formatter: (params) => {
        const first = Array.isArray(params) ? params[0] : params;
        const step = d.steps[first?.dataIndex ?? -1];
        if (!step) return "";
        const signed = (v: number) => byUnit(v, d.unit, { compact: true, signed: true });
        const ranked = [...parts].sort((a, b) => Math.abs(b.of(step)) - Math.abs(a.of(step)));
        return tooltipHtml({
          title: month(step.comparison.start),
          subtitle: `${d.metric_label} against ${month(step.base.start)}`,
          rows: [{ label: "Net change", value: signed(step.change.value) }],
          group: {
            title: "Largest effects",
            rows: ranked
              .slice(0, LARGEST)
              .map((p) => ({ label: p.label, value: signed(p.of(step)) })),
          },
        });
      },
    },
    series: [...bars, net],
  };
}
