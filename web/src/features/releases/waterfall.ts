import type { Release, ReleaseDiff } from "@/api/types";
import { axisLabel, axisLine, splitLine } from "@/components/chart/axis";
import { tooltipHtml } from "@/components/chart/ChartTooltip";
import type { ChartOption, CustomSeriesOption } from "@/components/chart/echarts";
import { labelGoesRight, type Tone } from "@/features/decomposition/waterfall";
import { byUnit, date, EMPTY, percent, tick } from "@/lib/format";
import { color } from "@/theme/tokens";
import { type Stage, shareOf, stagesOf, TONE_COLOR } from "./releases";

const ROW = 40;
const GAP = 8;
const LABEL_SPACE = 0.34;

export const waterfallHeight = (diff: ReleaseDiff) => stagesOf(diff).length * ROW + 40;

interface WaterfallContext {
  unit: string;
  older: Release | undefined;
  live: Release | undefined;
  tone: (value: number) => Tone;
}

/** Label at the bar, with arrow and sign for an effect. */
function barText(stage: Stage, unit: string): string {
  if (stage.kind === "level") return byUnit(stage.to, unit, { compact: true });
  const value = stage.to - stage.from;
  const text = byUnit(value, unit, { compact: true, signed: true });
  if (!/[1-9]/.test(text)) return text;
  return `${value > 0 ? "▲" : "▼"} ${text}`;
}

function tooltipOf(diff: ReleaseDiff, stage: Stage, { unit, older, live, tone }: WaterfallContext) {
  if (stage.kind === "level") {
    const release = stage.id === "older" ? older : live;
    return tooltipHtml({
      title: stage.label,
      rows: [
        { label: "Value", value: byUnit(stage.to, unit) },
        { label: "As of", value: release?.as_of ? date(release.as_of) : EMPTY },
        { label: "Run", value: release?.run_id ?? EMPTY },
      ],
    });
  }
  const value = stage.to - stage.from;
  const verdict = tone(value);
  const share = shareOf(diff, value);
  return tooltipHtml({
    title: stage.label,
    rows: [
      {
        label: "Effect",
        value: byUnit(value, unit, { signed: true }),
        tone: verdict === "neutral" ? undefined : verdict,
      },
      { label: "Share of the change", value: share === undefined ? "n/m" : percent(share) },
    ],
  });
}

/** From the value of the older release to the live one, one floating bar per effect. */
export function releaseWaterfallOption(diff: ReleaseDiff, context: WaterfallContext): ChartOption {
  const { unit, tone } = context;
  const stages = stagesOf(diff);
  const ends = stages.flatMap((s) => [s.from, s.to]);
  const [low, high] = [Math.min(...ends), Math.max(...ends)];
  const span = high - low || Math.abs(high) || 1;

  const fillOf = (s: Stage) => {
    if (s.kind === "step") return TONE_COLOR[tone(s.to - s.from)];
    return s.id === "older" ? color.basePeriod : color.accent;
  };

  const series: CustomSeriesOption = {
    type: "custom",
    clip: false,
    encode: { x: [1, 2], y: 0 },
    data: stages.map((s, i) => ({ value: [i, s.from, s.to], explainKey: s.num.explain_key })),
    renderItem: (params, api) => {
      const i = Number(api.value(0));
      const stage = stages[i];
      if (!stage) return null;
      const [x0 = 0, y = 0] = api.coord([stage.from, i]);
      const x1 = api.coord([stage.to, i])[0] ?? x0;
      const slot = Math.abs((api.coord([stage.to, i + 1])[1] ?? y + ROW) - y) || ROW;
      const thick = slot * 0.56;
      const plot = params.coordSys as unknown as { x: number; width: number };
      const level = stage.kind === "level";
      const [left, right] = [Math.min(x0, x1), Math.max(x0, x1)];
      const text = barText(stage, unit);
      const rightwards = labelGoesRight(
        text,
        { left, right, grows: stage.to >= stage.from },
        { left: plot.x, width: api.getWidth() },
      );
      return {
        type: "group",
        children: [
          {
            type: "rect",
            shape: { x: plot.x, y: y - slot / 2, width: plot.width, height: slot },
            style: { fill: color.accentTint, opacity: 0 },
            emphasis: { style: { opacity: 0.7 } },
          },
          {
            type: "rect",
            shape: {
              x: level ? x1 - 2 : left,
              y: y - thick / 2,
              width: level ? 4 : Math.max(right - left, 2),
              height: thick,
              r: 1,
            },
            style: { fill: fillOf(stage) },
          },
          ...(i < stages.length - 1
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
      data: stages.map((s) => s.label),
      axisLabel: { ...axisLabel, color: color.ink, fontSize: 13, interval: 0 },
      axisLine: { show: false },
      axisTick: { show: false },
    },
    xAxis: {
      type: "value",
      min: low - span * LABEL_SPACE,
      max: high + span * LABEL_SPACE,
      axisLabel: {
        ...axisLabel,
        showMinLabel: false,
        showMaxLabel: false,
        hideOverlap: true,
        formatter: (v: number) => tick(v, unit),
      },
      axisLine: { ...axisLine, onZero: false },
      splitLine: { ...splitLine, showMinLine: false, showMaxLine: false },
    },
    tooltip: {
      trigger: "item",
      formatter: (params) => {
        const item = Array.isArray(params) ? params[0] : params;
        const stage = stages[item?.dataIndex ?? -1];
        return stage ? tooltipOf(diff, stage, context) : "";
      },
    },
    series: [series],
  };
}
