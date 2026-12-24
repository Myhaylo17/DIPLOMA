/**
 * Every chart tooltip keeps one shape (A-040): a heading and two to five aligned figures. Formulas,
 * sources and SQL belong to the Explain drawer.
 */
import type { Scenario } from "@/api/types";
import type { ChartOption } from "@/components/chart/echarts";
import { waterfallOption } from "@/features/decomposition/waterfall";
import { eventsOption, precisionOption } from "@/features/methods/charts";
import { readEvents } from "@/features/methods/payload";
import { sparkline } from "@/features/overview/KpiCard";
import { matrixOption } from "@/features/overview/MatrixChart";
import { trend } from "@/features/overview/TrendPanel";
import { distortionOption, shiftOption, timelineOption, versionsOf } from "@/features/pit/charts";
import { sankeyOption } from "@/features/quality/sankey";
import { monthsOption, olderOf, stagesOf } from "@/features/releases/releases";
import { releaseWaterfallOption } from "@/features/releases/waterfall";
import { spreadOf } from "@/features/scenarios/compare";
import { dumbbellOption } from "@/features/scenarios/dumbbell";
import { fanOption, tornadoBars, tornadoOption } from "@/features/whatif/charts";
import { fixtures } from "./api";

const {
  decomposition,
  compare,
  benchmarks,
  pit,
  pitFleet,
  quality,
  simulate,
  meta,
  overview,
  releaseDiff,
} = fixtures;
const release = releaseDiff.diff;
const shifts = (pitFleet.by_key[0]?.rows ?? []).map((r) => ({ ...r, label: r.value }));
const key = (values: Record<string, string>) => Object.values(values).join(" · ");
const events = benchmarks.experiments
  .flatMap((e) => e.runs)
  .map((run) => readEvents(run.payload))
  .find((run) => run !== null);

type Formatter = (params: Record<string, unknown>) => string;

function tooltips(option: ChartOption, count: number, extra: Record<string, unknown> = {}) {
  const tooltip = Array.isArray(option.tooltip) ? option.tooltip[0] : option.tooltip;
  const format = tooltip?.formatter as unknown as Formatter;
  return Array.from({ length: count }, (_, dataIndex) => format({ dataIndex, ...extra })).filter(
    (html) => html !== "",
  );
}

const versions = versionsOf(pit, pit.versions[0]?.key ?? {});
const bars = tornadoBars(simulate, "profit", (_lever, value) => value);
const spread = spreadOf({ result: simulate } as Scenario, "profit");
const dumbbell = spread
  ? dumbbellOption([{ name: "A", spread, stale: false, draws: 1000 }], "x")
  : {};
const CHARTS: [string, string[]][] = [
  ...overview.kpis.map((kpi): [string, string[]] => [
    `sparkline of ${kpi.id}`,
    tooltips(sparkline(kpi), kpi.sparkline.length),
  ]),
  ["weekly trend", tooltips(trend(overview, "money"), overview.weekly.length)],
  [
    "matrix",
    overview.matrix
      ? tooltips(matrixOption(meta, overview.matrix), overview.matrix.points.length)
      : [],
  ],
  [
    "waterfall",
    tooltips(waterfallOption(decomposition, { tone: () => "neutral", segmentLabel: key }), 6),
  ],
  ["methods", tooltips(precisionOption(compare), compare.methods.length)],
  [
    "events",
    events
      ? tooltips(
          eventsOption(events.events, events.target, (e) => e.event),
          6,
        )
      : [],
  ],
  ["distortion", tooltips(distortionOption(pit), pit.monthly.length)],
  ["shift", tooltips(shiftOption(shifts), shifts.length)],
  [
    "versions",
    tooltips(timelineOption(versions, pit.period, "rate"), versions.length, {
      seriesType: "custom",
    }),
  ],
  ["row flow", tooltips(sankeyOption(quality), 4, { dataType: "edge" })],
  ["fan", tooltips(fanOption(simulate, "profit", "x", true), 12)],
  ["tornado", tooltips(tornadoOption(bars, 0.1, "x", bars.length), bars.length)],
  // The first mark is the baseline itself: it has nothing to say.
  ["dumbbell", tooltips(dumbbell, 2)],
  [
    "release months",
    release
      ? tooltips(monthsOption(releaseDiff, release, "good-up", undefined), release.months.length)
      : [],
  ],
  [
    "release waterfall",
    release
      ? tooltips(
          releaseWaterfallOption(release, {
            unit: releaseDiff.unit,
            older: olderOf(releaseDiff),
            live: releaseDiff.releases.find((r) => r.live),
            tone: () => "neutral",
          }),
          stagesOf(release).length,
        )
      : [],
  ],
];

describe("chart tooltips", () => {
  it.each(CHARTS)("%s: a heading and two to five figures", (_name, htmls) => {
    expect(htmls.length).toBeGreaterThan(0);
    for (const html of htmls) {
      const box = document.createElement("div");
      box.innerHTML = html;
      const figures = box.querySelectorAll("dd");
      expect(figures.length).toBeGreaterThanOrEqual(2);
      expect(figures.length).toBeLessThanOrEqual(5);
      expect(box.textContent.length).toBeLessThan(260);
    }
  });
});
