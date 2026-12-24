import type { Num, Release, ReleaseDiff, ReleaseDiffResponse } from "@/api/types";
import { axisLabel, axisLine, splitLine } from "@/components/chart/axis";
import { tooltipHtml } from "@/components/chart/ChartTooltip";
import type { BarSeriesOption, ChartOption, ScatterSeriesOption } from "@/components/chart/echarts";
import type { SelectOption } from "@/components/Select";
import type { Tone } from "@/features/decomposition/waterfall";
import { byUnit, date, EMPTY, month, timestamp, tick } from "@/lib/format";
import { color } from "@/theme/tokens";

export type Direction = "good-up" | "good-down" | "neutral";

export const OLDER = "Older release";
export const LIVE = "Live release";

/** The release a response compares against. */
export const olderOf = (data: ReleaseDiffResponse): Release | undefined =>
  data.releases.find((r) => r.version === data.base_version);

export const liveOf = (data: ReleaseDiffResponse): Release | undefined =>
  data.releases.find((r) => r.live);

/** Version, run and as-of date in one line, as an Excel fact and in a sentence. */
export function describeRelease(release: Release | undefined): string {
  if (!release) return EMPTY;
  return [
    release.version,
    `run ${release.run_id ?? EMPTY}`,
    `as of ${release.as_of ? date(release.as_of) : EMPTY}`,
  ].join(" · ");
}

/** Older releases to choose from: published time and run id in the label, the version beside it. */
export function releaseOptions(releases: Release[]): SelectOption[] {
  return releases
    .filter((r) => !r.live)
    .map((r) => ({
      value: r.version,
      label: [r.published_at ? timestamp(r.published_at) : EMPTY, `run ${r.run_id ?? EMPTY}`].join(
        " · ",
      ),
      hint: r.version,
    }));
}

/** The value meaning every month in the month picker. */
export const ALL_MONTHS = "";

/** Revised months, and the chosen one even when the link names a month that is not revised. */
export function monthOptions(diff: ReleaseDiff, picked: string | undefined): SelectOption[] {
  return [
    { value: ALL_MONTHS, label: "All months" },
    ...diff.months
      .filter((m) => m.revised || m.month === picked)
      .map((m) => ({ value: m.month, label: month(m.month) })),
  ];
}

/** A change smaller than a cent is neither good nor bad. */
export function toneOf(direction: Direction, value: number): Tone {
  if (Math.abs(value) < 0.005 || direction === "neutral") return "neutral";
  return value > 0 === (direction === "good-up") ? "positive" : "negative";
}

export const TONE_COLOR: Record<Tone, string> = {
  positive: color.positive,
  negative: color.negative,
  neutral: color.lineStrong,
};

/** Net change per shared month; a diamond marks each revised month, also one that nets to 0. */
export function monthsOption(
  data: ReleaseDiffResponse,
  diff: ReleaseDiff,
  direction: Direction,
  picked: string | undefined,
): ChartOption {
  const rows = diff.months;
  const bars: BarSeriesOption = {
    type: "bar",
    name: "Net change",
    barMaxWidth: 36,
    cursor: "pointer",
    data: rows.map((m) => ({
      value: m.change.value,
      explainKey: m.change.explain_key,
      itemStyle: {
        color: TONE_COLOR[toneOf(direction, m.change.value)],
        borderColor: color.ink,
        borderWidth: m.month === picked ? 2 : 0,
        borderRadius: 2,
      },
    })),
  };
  const marks: ScatterSeriesOption = {
    type: "scatter",
    name: "Revised month",
    symbol: "diamond",
    symbolSize: 11,
    z: 5,
    cursor: "pointer",
    itemStyle: { color: color.ink, borderColor: color.surface, borderWidth: 1.5 },
    data: rows.map((m) => (m.revised ? m.change.value : null)),
  };
  return {
    grid: { left: 72, right: 16, top: 40, bottom: 28 },
    legend: { top: 0, left: 0, itemWidth: 12, itemHeight: 8, selectedMode: false },
    xAxis: {
      type: "category",
      data: rows.map((m) => month(m.month)),
      axisLabel: { ...axisLabel, hideOverlap: true },
      axisLine: { ...axisLine, onZero: true },
      axisTick: { show: false },
    },
    yAxis: {
      type: "value",
      axisLabel: { ...axisLabel, formatter: (v: number) => tick(v, data.unit) },
      splitLine,
    },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow" },
      formatter: (params) => {
        const first = Array.isArray(params) ? params[0] : params;
        const m = rows[first?.dataIndex ?? -1];
        if (!m) return "";
        const verdict = toneOf(direction, m.change.value);
        return tooltipHtml({
          title: month(m.month),
          subtitle: m.revised ? "Revised" : "Unchanged",
          rows: [
            {
              label: "Net change",
              value: byUnit(m.change.value, data.unit, { signed: true }),
              tone: verdict === "neutral" ? undefined : verdict,
            },
            { label: OLDER, value: byUnit(m.base.value, data.unit) },
            { label: LIVE, value: byUnit(m.comparison.value, data.unit) },
          ],
        });
      },
    },
    series: [bars, marks],
  };
}

/** One row of the waterfall: a level of the metric, or the effect that moves it. */
export interface Stage {
  id: string;
  label: string;
  kind: "level" | "step";
  num: Num;
  /** Where the bar starts and ends on the value axis. */
  from: number;
  to: number;
}

/** Older value, one step per factor (entry/exit only when it is not zero), live value. */
export function stagesOf(diff: ReleaseDiff): Stage[] {
  const first = diff.base_value.value;
  const stages: Stage[] = [
    { id: "older", label: OLDER, kind: "level", num: diff.base_value, from: first, to: first },
  ];
  let at = first;
  for (const effect of diff.effects) {
    if (effect.kind === "entry_exit" && effect.value.value === 0) continue;
    const to = at + effect.value.value;
    stages.push({
      id: effect.id,
      label: effect.label,
      kind: "step",
      num: effect.value,
      from: at,
      to,
    });
    at = to;
  }
  const last = diff.comparison_value.value;
  stages.push({
    id: "live",
    label: LIVE,
    kind: "level",
    num: diff.comparison_value,
    from: last,
    to: last,
  });
  return stages;
}

/** Share of the net change; undefined when the net change is 0, where a share means nothing. */
export const shareOf = (diff: ReleaseDiff, value: number): number | undefined =>
  diff.change.value === 0 ? undefined : value / diff.change.value;

/** Whether the residual is more than the rounding of a cent. */
export const hasResidual = (diff: ReleaseDiff) => Math.abs(diff.residual.value) >= 0.005;

/** The dimensions that a list of segment keys uses, in the order of the profile. */
export function keyDimensions(keys: Record<string, string>[], order: string[]): string[] {
  const used = [...new Set(keys.flatMap((k) => Object.keys(k)))];
  const rank = (id: string) => {
    const at = order.indexOf(id);
    return at < 0 ? order.length : at;
  };
  return used.sort((a, b) => rank(a) - rank(b));
}
