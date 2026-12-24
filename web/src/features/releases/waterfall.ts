import type { Release, ReleaseDiff } from "@/api/types";
import { tooltipHtml } from "@/components/chart/ChartTooltip";
import type { ChartOption } from "@/components/chart/echarts";
import { barsHeight, floatingBars, type Tone } from "@/components/chart/waterfall";
import { byUnit, date, EMPTY, percent } from "@/lib/format";
import { type Stage, shareOf, stagesOf } from "./releases";

export const waterfallHeight = (diff: ReleaseDiff) => barsHeight(stagesOf(diff).length);

interface WaterfallContext {
  unit: string;
  older: Release | undefined;
  live: Release | undefined;
  tone: (value: number) => Tone;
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
  const stages = stagesOf(diff);
  return floatingBars({
    bars: stages.map((s) => ({ ...s, explainKey: s.num.explain_key })),
    unit: context.unit,
    tone: (bar) => context.tone(bar.to - bar.from),
    tooltip: (bar) => {
      const stage = stages.find((s) => s.id === bar.id);
      return stage ? tooltipOf(diff, stage, context) : "";
    },
  });
}
