import { useMemo } from "react";
import { useReleaseDiffQuery } from "@/api/queries";
import type { Release, ReleaseDiff, ReleaseDiffResponse } from "@/api/types";
import { Badge } from "@/components/Badge";
import { Chart } from "@/components/chart/Chart";
import { ChartTable } from "@/components/ChartTable";
import { type Column, DataTable } from "@/components/DataTable";
import { Notices } from "@/components/Notices";
import { Num } from "@/components/Num";
import { Panel } from "@/components/Panel";
import { EmptyState, ErrorState, QueryState } from "@/components/QueryState";
import { Select } from "@/components/Select";
import { Button } from "@/components/ui/button";
import type { Formatted } from "@/lib/excel";
import { date, EMPTY, month, percent, residual, timestamp } from "@/lib/format";
import type { ReportScope } from "@/shell/useReport";
import {
  dimensionLabel,
  metricDirection,
  useApp,
  valueLabel,
  valueWithId,
} from "@/state/appContext";
import {
  ALL_MONTHS,
  describeRelease,
  hasResidual,
  keyDimensions,
  LIVE,
  liveOf,
  monthOptions,
  monthsOption,
  OLDER,
  olderOf,
  releaseOptions,
  type Stage,
  shareOf,
  stagesOf,
  toneOf,
} from "./releases";
import { releaseWaterfallOption, waterfallHeight } from "./waterfall";

type Month = ReleaseDiff["months"][number];
type Metric = ReleaseDiff["metrics"][number];
type Segment = ReleaseDiff["segments"][number];
type Row = ReleaseDiff["by_dimension"][number]["rows"][number];

function ReleaseCard({ role, release }: { role: string; release: Release | undefined }) {
  return (
    <section
      aria-label={role}
      className="min-w-0 rounded-card border border-line bg-surface shadow-card px-4 py-3"
    >
      <p className="text-xs text-ink-muted">{role}</p>
      <p className="font-mono text-sm font-medium break-all">{release?.version ?? EMPTY}</p>
      <p className="mt-0.5 text-xs text-ink-muted">
        run {release?.run_id ?? EMPTY} · as of {release?.as_of ? date(release.as_of) : EMPTY}
        {release?.published_at && <> · published {timestamp(release.published_at)}</>}
      </p>
    </section>
  );
}

function Picker({ data }: { data: ReleaseDiffResponse }) {
  const { url } = useApp();
  const options = releaseOptions(data.releases);
  if (options.length === 0) return null;
  return (
    <Select
      label="Compare live with"
      value={data.base_version ?? ""}
      options={options}
      onChange={(version) => {
        url.patch({ base_version: version, release_month: undefined });
      }}
    />
  );
}

const list = new Intl.ListFormat("en", { style: "long", type: "conjunction" });

/** Speaks of the chosen metric and filters only, and names the other metrics that were revised. */
function Verdict({ data, diff }: { data: ReleaseDiffResponse; diff: ReleaseDiff }) {
  const { meta, scope } = useApp();
  const entry = diff.metrics.find((m) => m.id === data.metric_id);
  const revised = entry?.revised_months ?? diff.revised_months;
  const change = entry?.change ?? diff.change;
  const shared = diff.months.length;
  const quiet = revised.value === 0;
  const months = shared === 1 ? "month" : "months";
  const filtered = scope.filters ? " for the chosen filters" : "";
  const others = diff.metrics.filter((m) => m.id !== data.metric_id && m.revised_months.value > 0);
  return (
    <section aria-label="Verdict" className="border-l-4 border-accent pl-4">
      <h2 className="font-display text-lg font-semibold">
        {shared === 0 ? (
          "The two releases have no month in common."
        ) : quiet ? (
          `${data.metric_label} did not change in the ${shared} shared ${months}${filtered}.`
        ) : (
          <>
            <Num num={revised} unit="count" label="Revised months" /> of {shared} shared {months}{" "}
            changed{filtered}: net{" "}
            <Num
              num={change}
              unit={data.unit}
              direction={metricDirection(meta, data.metric_id)}
              label={`Net change of ${data.metric_label}`}
            />
            .
          </>
        )}
      </h2>
      {quiet && others.length > 0 && (
        <p className="mt-1 max-w-prose font-medium">
          Other metrics were revised: {list.format(others.map((m) => m.label))}. The table below
          says in how many months.
        </p>
      )}
      {quiet && others.length === 0 && shared > 0 && (
        <p className="mt-1 max-w-prose text-ink-muted">
          Neither did any other metric of this profile{filtered}.
        </p>
      )}
      {!quiet && (
        <p className="mt-1 max-w-prose text-ink-muted">
          A revised month can still show a net change of 0 when its changes offset each other. The
          table below says which months were revised.
        </p>
      )}
      {(diff.new_months.length > 0 || diff.dropped_months.length > 0) && (
        <ul className="mt-2 space-y-0.5 text-sm">
          {diff.new_months.length > 0 && (
            <li>
              Only in the live release: {diff.new_months.map(month).join(", ")}. New months, not a
              revision.
            </li>
          )}
          {diff.dropped_months.length > 0 && (
            <li>
              Only in the older release: {diff.dropped_months.map(month).join(", ")}. Dropped
              months, not a revision.
            </li>
          )}
        </ul>
      )}
    </section>
  );
}

/** `everyMonth`: the table covers all shared months, whatever month is picked. */
function scopeOf(data: ReleaseDiffResponse, everyMonth = false): ReportScope {
  return {
    facts: [
      [OLDER, describeRelease(olderOf(data))],
      [LIVE, describeRelease(liveOf(data))],
      ["Months", data.month && !everyMonth ? month(data.month) : "All shared months"],
    ],
  };
}

function MetricsPanel({ data, diff }: { data: ReleaseDiffResponse; diff: ReleaseDiff }) {
  const { meta } = useApp();
  const columns: Column<Metric>[] = [
    { id: "metric", header: "Metric", sort: (m) => m.label, render: (m) => m.label },
    {
      id: "revised",
      header: "Revised months",
      align: "right",
      sort: (m) => m.revised_months.value,
      format: "count",
      render: (m) => (
        <Num num={m.revised_months} unit="count" label={`${m.label}, revised months`} />
      ),
    },
    {
      id: "change",
      header: "Net change",
      align: "right",
      sort: (m) => m.change.value,
      value: (m) => ({ value: m.change.value, format: m.unit as Formatted["format"] }),
      render: (m) => (
        <Num
          num={m.change}
          unit={m.unit}
          direction={metricDirection(meta, m.id)}
          label={`${m.label}, net change`}
        />
      ),
    },
  ];
  return (
    <Panel
      title="Revisions by metric"
      hint="Over every month that both releases contain, whatever month is picked below."
    >
      <DataTable
        columns={columns}
        rows={diff.metrics}
        rowKey={(m) => m.id}
        caption="Revised months and net change of every metric"
        exportName="revisions by metric"
        exportScope={scopeOf(data, true)}
        isMarked={(m) => m.id === data.metric_id}
      />
    </Panel>
  );
}

function MonthsPanel({ data, diff }: { data: ReleaseDiffResponse; diff: ReleaseDiff }) {
  const { meta, url } = useApp();
  const picked = url.get("release_month");
  const direction = metricDirection(meta, data.metric_id);
  const option = useMemo(
    () => monthsOption(data, diff, direction, picked),
    [data, diff, direction, picked],
  );
  const pick = (value: string | undefined) => {
    url.patch({ release_month: value === ALL_MONTHS ? undefined : value });
  };
  const columns: Column<Month>[] = [
    {
      id: "month",
      header: "Month",
      sort: (m) => m.month,
      format: "month",
      render: (m) =>
        m.revised ? (
          <button
            type="button"
            aria-pressed={m.month === picked}
            aria-label={`Show ${month(m.month)} only`}
            className="rounded-xs whitespace-nowrap text-accent hover:underline aria-pressed:font-semibold"
            onClick={() => {
              pick(m.month === picked ? ALL_MONTHS : m.month);
            }}
          >
            {month(m.month)}
          </button>
        ) : (
          <span className="whitespace-nowrap">{month(m.month)}</span>
        ),
    },
    {
      id: "status",
      header: "Status",
      sort: (m) => (m.revised ? "Revised" : "Unchanged"),
      render: (m) =>
        m.revised ? <Badge tone="accent">◆ Revised</Badge> : <Badge>Unchanged</Badge>,
    },
    {
      id: "base",
      header: OLDER,
      align: "right",
      sort: (m) => m.base.value,
      format: "money",
      render: (m) => <Num num={m.base} unit={data.unit} />,
    },
    {
      id: "comparison",
      header: LIVE,
      align: "right",
      sort: (m) => m.comparison.value,
      format: "money",
      render: (m) => <Num num={m.comparison} unit={data.unit} />,
    },
    {
      id: "change",
      header: "Net change",
      align: "right",
      sort: (m) => m.change.value,
      format: "money",
      render: (m) => <Num num={m.change} unit={data.unit} direction={direction} />,
    },
  ];
  const choosable = picked !== undefined || diff.months.some((m) => m.revised);
  return (
    <Panel
      title="Change per month"
      hint={`${data.metric_label}: live value minus older value in each month both releases contain. A diamond marks a revised month; click one to look at it alone.`}
      actions={
        choosable && (
          <Select
            label="Month"
            value={picked ?? ALL_MONTHS}
            options={monthOptions(diff, picked)}
            onChange={(value) => {
              pick(value);
            }}
          />
        )
      }
    >
      <Chart
        option={option}
        height={300}
        label={`${data.metric_label}: net change per month between the older and the live release`}
        onSelect={(event) => {
          const target = diff.months[event.dataIndex];
          if (target?.revised) pick(target.month === picked ? ALL_MONTHS : target.month);
        }}
      />
      <ChartTable
        columns={columns}
        rows={diff.months}
        rowKey={(m) => m.month}
        caption={`${data.metric_label} per month in both releases`}
        exportName={`months ${data.metric_label}`}
        exportScope={scopeOf(data, true)}
      />
    </Panel>
  );
}

function WaterfallPanel({ data, diff }: { data: ReleaseDiffResponse; diff: ReleaseDiff }) {
  const { meta } = useApp();
  const direction = metricDirection(meta, data.metric_id);
  const stages = useMemo(() => stagesOf(diff), [diff]);
  const option = useMemo(
    () =>
      releaseWaterfallOption(diff, {
        unit: data.unit,
        older: olderOf(data),
        live: liveOf(data),
        tone: (value) => toneOf(direction, value),
      }),
    [data, diff, direction],
  );
  const columns: Column<Stage>[] = [
    { id: "stage", header: "Step", render: (s) => s.label, sort: (s) => s.label },
    {
      id: "value",
      header: "Value",
      align: "right",
      sort: (s) => s.num.value,
      format: "money",
      render: (s) =>
        s.kind === "level" ? (
          <Num num={s.num} unit={data.unit} label={s.label} />
        ) : (
          <Num num={s.num} unit={data.unit} direction="neutral" label={s.label} />
        ),
    },
    {
      id: "share",
      header: "Share of the change",
      align: "right",
      sort: (s) => (s.kind === "step" ? (shareOf(diff, s.num.value) ?? null) : null),
      format: "share",
      render: (s) => {
        const share = s.kind === "step" ? shareOf(diff, s.num.value) : undefined;
        return share === undefined ? EMPTY : percent(share);
      },
    },
  ];
  const where = data.month ? month(data.month) : "all shared months";
  return (
    <Panel
      title="Which factor moved"
      hint={`${data.metric_label} in ${where}, from the older value to the live one. The effects of the factors and of entry/exit add up to the change.`}
    >
      <Chart
        option={option}
        height={waterfallHeight(diff)}
        label={`${data.metric_label}: from the older release to the live release, by factor`}
      />
      <p className="mt-2 text-xs text-ink-muted" data-testid="release-residual">
        Residual:{" "}
        <Num num={diff.residual} text={residual(diff.residual.value, data.unit)} label="Residual" />
        {hasResidual(diff) && (
          <Badge tone="warning" className="ml-2">
            Part of the change is not explained
          </Badge>
        )}
      </p>
      <ChartTable
        columns={columns}
        rows={stages}
        rowKey={(s) => s.id}
        caption={`Steps from the older to the live ${data.metric_label}`}
        exportName={`factors ${data.metric_label}`}
        exportScope={scopeOf(data)}
      />
    </Panel>
  );
}

function BreakdownPanel({ data, diff }: { data: ReleaseDiffResponse; diff: ReleaseDiff }) {
  const { meta } = useApp();
  const direction = metricDirection(meta, data.metric_id);
  const columns = (dimension: string): Column<Row>[] => [
    {
      id: "value",
      header: dimensionLabel(meta, dimension),
      sort: (r) => valueLabel(meta, dimension, r.value),
      value: (r) => valueWithId(meta, dimension, r.value),
      render: (r) => valueLabel(meta, dimension, r.value),
    },
    {
      id: "base",
      header: OLDER,
      align: "right",
      sort: (r) => r.base.value,
      format: "money",
      render: (r) => <Num num={r.base} unit={data.unit} />,
    },
    {
      id: "comparison",
      header: LIVE,
      align: "right",
      sort: (r) => r.comparison.value,
      format: "money",
      render: (r) => <Num num={r.comparison} unit={data.unit} />,
    },
    {
      id: "change",
      header: "Net change",
      align: "right",
      sort: (r) => r.change.value,
      format: "money",
      render: (r) => <Num num={r.change} unit={data.unit} direction={direction} />,
    },
  ];
  return (
    <Panel title="By dimension" hint="Where the revision sits, one table per way of splitting it.">
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
        {diff.by_dimension.map((b) => (
          <DataTable
            key={b.dimension}
            columns={columns(b.dimension)}
            rows={b.rows}
            rowKey={(r) => r.value}
            caption={`Revision of ${data.metric_label} by ${b.label}`}
            exportName={`by ${b.label}`}
            exportScope={scopeOf(data)}
          />
        ))}
      </div>
    </Panel>
  );
}

function SegmentsPanel({ data, diff }: { data: ReleaseDiffResponse; diff: ReleaseDiff }) {
  const { meta } = useApp();
  const direction = metricDirection(meta, data.metric_id);
  const dimensions = keyDimensions(
    diff.segments.map((s) => s.key),
    meta.dimensions.map((d) => d.id),
  );
  const columns: Column<Segment>[] = [
    {
      id: "month",
      header: "Month",
      sort: (s) => s.month,
      format: "month",
      render: (s) => <span className="whitespace-nowrap">{month(s.month)}</span>,
    },
    ...dimensions.map((dimension): Column<Segment> => ({
      id: dimension,
      header: dimensionLabel(meta, dimension),
      sort: (s) => valueLabel(meta, dimension, s.key[dimension] ?? ""),
      value: (s) => valueWithId(meta, dimension, s.key[dimension] ?? ""),
      render: (s) => valueLabel(meta, dimension, s.key[dimension] ?? ""),
    })),
    {
      id: "base",
      header: OLDER,
      align: "right",
      sort: (s) => s.base.value,
      format: "money",
      render: (s) => <Num num={s.base} unit={data.unit} />,
    },
    {
      id: "comparison",
      header: LIVE,
      align: "right",
      sort: (s) => s.comparison.value,
      format: "money",
      render: (s) => <Num num={s.comparison} unit={data.unit} />,
    },
    {
      id: "change",
      header: "Net change",
      align: "right",
      sort: (s) => s.change.value,
      format: "money",
      render: (s) => <Num num={s.change} unit={data.unit} direction={direction} />,
    },
  ];
  return (
    <Panel
      title="Largest revised segments"
      hint="The cells of month and segment that changed most; changes of 0 are left out."
    >
      <DataTable
        columns={columns}
        rows={diff.segments}
        rowKey={(s) => `${s.month}:${Object.values(s.key).join("/")}`}
        caption={`Largest revised segments of ${data.metric_label}`}
        exportName="revised segments"
        exportScope={scopeOf(data)}
        initialSort={{ id: "change", desc: true }}
        empty={<EmptyState title="No segment changed" />}
      />
    </Panel>
  );
}

function Compared({ data, diff }: { data: ReleaseDiffResponse; diff: ReleaseDiff }) {
  return (
    <div className="space-y-5">
      <Verdict data={data} diff={diff} />
      {diff.months.length > 0 && (
        <>
          <MetricsPanel data={data} diff={diff} />
          <MonthsPanel data={data} diff={diff} />
        </>
      )}
      {diff.revised_months.value > 0 && (
        <>
          <WaterfallPanel data={data} diff={diff} />
          <BreakdownPanel data={data} diff={diff} />
          <SegmentsPanel data={data} diff={diff} />
        </>
      )}
    </div>
  );
}

function Answer({ data }: { data: ReleaseDiffResponse }) {
  const older = olderOf(data);
  const live = liveOf(data);
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-3" data-print="hide">
        <Picker data={data} />
      </div>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        {data.status !== "single_release" && <ReleaseCard role={OLDER} release={older} />}
        <ReleaseCard role={LIVE} release={live} />
      </div>
      {data.status === "compared" && data.diff ? (
        <Compared data={data} diff={data.diff} />
      ) : (
        <section
          aria-label={data.status === "single_release" ? "Only one release" : "Not comparable"}
          className="rounded-card border border-line bg-surface shadow-card"
        >
          <EmptyState
            title={
              data.status === "single_release"
                ? "There is no earlier release to compare with"
                : "These releases cannot be compared"
            }
          >
            {data.message}
          </EmptyState>
        </section>
      )}
      <Notices notices={data.notices} />
    </div>
  );
}

/** Whether months that were already closed changed when the data were loaded again (ADR-0021). */
export function ReleasesPage() {
  const { scope, url } = useApp();
  const base = url.get("base_version");
  const picked = url.get("release_month");
  const query = useReleaseDiffQuery({
    metric_id: scope.metric_id,
    ...(base ? { base_version: base } : {}),
    ...(picked ? { month: picked } : {}),
    ...(scope.filters ? { filters: scope.filters } : {}),
    ...(scope.profile ? { profile: scope.profile } : {}),
  });
  if (query.isError) {
    return (
      <div className="space-y-3">
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
        {(base ?? picked) && (
          <Button
            onClick={() => {
              url.patch({ base_version: undefined, release_month: undefined });
            }}
          >
            Back to the newest release, all months
          </Button>
        )}
      </div>
    );
  }
  return (
    <QueryState query={query} height={560}>
      {(data) => <Answer data={data} />}
    </QueryState>
  );
}
