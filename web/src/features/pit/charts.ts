import type { PitResponse, PitVersion } from "@/api/types";
import { axisLabel, axisLine, splitLine } from "@/components/chart/axis";
import { tooltipHtml } from "@/components/chart/ChartTooltip";
import type {
  BarSeriesOption,
  ChartOption,
  CustomSeriesOption,
  LineSeriesOption,
} from "@/components/chart/echarts";
import { byUnit, date, month, percent, tick } from "@/lib/format";
import { color } from "@/theme/tokens";

/** Distortion per month: what the naive join adds to the past or takes from it. */
export function distortionOption(data: PitResponse): ChartOption {
  const rows = data.monthly;
  const bars: BarSeriesOption = {
    type: "bar",
    barMaxWidth: 36,
    itemStyle: { color: color.accent, borderRadius: 2 },
    data: rows.map((r) => ({
      value: r.difference.value,
      explainKey: r.difference.explain_key,
    })),
  };
  return {
    grid: { left: 60, right: 12, top: 24, bottom: 28 },
    xAxis: {
      type: "category",
      data: rows.map((r) => month(r.month)),
      axisLabel,
      axisLine,
      axisTick: { show: false },
    },
    yAxis: {
      type: "value",
      axisLabel: { ...axisLabel, formatter: (v: number) => tick(v, "money") },
      splitLine,
    },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow" },
      formatter: (params) => {
        const first = Array.isArray(params) ? params[0] : params;
        const r = rows[first?.dataIndex ?? -1];
        if (!r) return "";
        return tooltipHtml({
          title: month(r.month),
          rows: [
            { label: "SCD2 PIT (Truth)", value: byUnit(r.pit.value, "money") },
            { label: "Naive", value: byUnit(r.naive.value, "money") },
            {
              label: "Distortion",
              value: byUnit(r.difference.value, "money", { signed: true }),
            },
            {
              label: "Relative",
              value: r.pit.value
                ? percent(r.difference.value / r.pit.value, { signed: true })
                : "n/m",
            },
          ],
          source: "the same rentals valued twice: by the version of that day and by today's one",
          trust: "both sums are exact; only the choice of version differs",
        });
      },
    },
    series: [bars],
  };
}

const sameKey = (a: Record<string, string>, b: Record<string, string>) =>
  Object.keys(a).every((k) => a[k] === b[k]);

export const versionsOf = (data: PitResponse, key: Record<string, string>): PitVersion[] =>
  data.versions
    .filter((v) => sameKey(v.key, key))
    .sort((a, b) => a.valid_from.localeCompare(b.valid_from));

const utc = (iso: string) => Date.parse(`${iso.slice(0, 10)}T00:00:00Z`);

export const validity = (v: PitVersion) =>
  `${date(v.valid_from)} → ${v.valid_to ? date(v.valid_to) : "now"}`;

/**
 * Versions of one key over time. The dashed line is the rate the naive join uses everywhere, so the
 * tinted area between it and a version is exactly the distortion of that time.
 */
export function timelineOption(versions: PitVersion[], period: PitResponse["period"]): ChartOption {
  const current = versions.find((v) => v.is_current) ?? versions.at(-1);
  const end = Math.max(utc(period.end), ...versions.map((v) => utc(v.valid_to ?? v.valid_from)));
  const rates = versions.map((v) => v.rate.value);
  const [low, high] = [Math.min(...rates), Math.max(...rates)];
  const pad = (high - low || high || 1) * 0.2;

  const segments: CustomSeriesOption = {
    type: "custom",
    clip: true,
    encode: { x: [0, 1], y: 2 },
    data: versions.map((v) => ({
      value: [utc(v.valid_from), v.valid_to ? utc(v.valid_to) : end, v.rate.value],
      explainKey: v.rate.explain_key,
    })),
    renderItem: (params, api) => {
      const v = versions[params.dataIndex];
      if (!v) return null;
      const [x0 = 0, y = 0] = api.coord([api.value(0), api.value(2)]);
      const x1 = api.coord([api.value(1), api.value(2)])[0] ?? x0;
      const naiveY = api.coord([api.value(0), current?.rate.value ?? 0])[1] ?? y;
      const width = Math.max(x1 - x0 - 1, 1);
      return {
        type: "group",
        children: [
          {
            type: "rect",
            shape: { x: x0, y: Math.min(y, naiveY), width, height: Math.abs(naiveY - y) },
            style: { fill: color.accentTint },
          },
          {
            type: "rect",
            shape: { x: x0, y: y - 3, width, height: 6, r: 1 },
            style: { fill: v.is_current ? color.accent : color.lineStrong },
          },
          // A wide invisible target around the thin bar.
          {
            type: "rect",
            shape: { x: x0, y: y - 12, width, height: 24 },
            style: { fill: "transparent" },
          },
        ],
      };
    },
  };
  const naive: LineSeriesOption = {
    type: "line",
    data: [],
    markLine: {
      silent: true,
      symbol: "none",
      lineStyle: { color: color.accent, type: "dashed", width: 1.5 },
      label: {
        position: "insideStartTop",
        formatter: "Naive: today's rate for every date",
        color: color.accent,
        fontSize: 12,
      },
      data: current ? [{ yAxis: current.rate.value }] : [],
    },
    markArea: {
      silent: true,
      itemStyle: { color: color.basePeriod, opacity: 0.12 },
      label: { color: color.inkMuted, fontSize: 12, position: "insideTop" },
      data: [[{ name: "Audited period", xAxis: utc(period.start) }, { xAxis: utc(period.end) }]],
    },
  };

  return {
    // Business dates are plain days: draw them without a time-zone shift.
    useUTC: true,
    grid: { left: 64, right: 16, top: 16, bottom: 28 },
    xAxis: {
      type: "time",
      min: Math.min(...versions.map((v) => utc(v.valid_from))),
      max: end,
      axisLabel: { ...axisLabel, hideOverlap: true },
      axisLine,
      splitLine: { show: false },
    },
    yAxis: {
      type: "value",
      min: Math.max(0, low - pad),
      max: high + pad,
      axisLabel: {
        ...axisLabel,
        showMinLabel: false,
        showMaxLabel: false,
        formatter: (v: number) => tick(v, "money"),
      },
      splitLine,
    },
    tooltip: {
      trigger: "item",
      formatter: (params) => {
        const item = Array.isArray(params) ? params[0] : params;
        const v = item?.seriesType === "custom" ? versions[item.dataIndex] : undefined;
        if (!v) return "";
        const gap = current ? current.rate.value / v.rate.value - 1 : 0;
        return tooltipHtml({
          title: `Version ${v.version}${v.is_current ? " (current)" : ""}`,
          rows: [
            { label: "valid_from → valid_to", value: validity(v) },
            { label: "Rate per day", value: byUnit(v.rate.value, "money") },
            { label: "Bookings in the period", value: byUnit(v.bookings.value, "count") },
            {
              label: "Naive uses",
              value: v.is_current ? "the same rate" : `${percent(gap, { signed: true })} of it`,
            },
          ],
          source: "SCD2 dimension, one row per version",
          trust: "exact: the version valid on the booking date",
        });
      },
    },
    series: [naive, segments],
  };
}
