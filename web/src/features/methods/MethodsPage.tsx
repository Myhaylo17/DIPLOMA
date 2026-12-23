import { ArrowRight } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { useBenchmarksQuery, useCompareQuery, useHealthQuery } from "@/api/queries";
import type { CompareResponse, Experiment, MethodResult } from "@/api/types";
import { Badge } from "@/components/Badge";
import { Chart } from "@/components/chart/Chart";
import { type Column, DataTable } from "@/components/DataTable";
import { Notices } from "@/components/Notices";
import { Num } from "@/components/Num";
import { Panel } from "@/components/Panel";
import { EmptyState, QueryState } from "@/components/QueryState";
import { Select } from "@/components/Select";
import {
  byUnit,
  month,
  number,
  percent,
  period,
  residual,
  scientific,
  timestamp,
} from "@/lib/format";
import { PAGES } from "@/shell/pages";
import type { ReportScope } from "@/shell/useReport";
import { metricLabel, useApp } from "@/state/appContext";
import { eventsOption, failuresOf, precisionOption, ratioText, smallText } from "./charts";
import {
  defaultRun,
  headline,
  type EventsRun,
  type MethodsRun,
  type MethodStats,
  type PlantedEvent,
  readEvents,
  readMethods,
  type Run,
} from "./payload";

const FAILURE = {
  residual: "leaves a residual",
  order: "depends on the order",
} as const;

function LiveComparison({ data }: { data: CompareResponse }) {
  const option = useMemo(() => precisionOption(data), [data]);
  const exits = data.methods.some((m) => m.entry_exit.value !== 0);
  const columns: Column<MethodResult>[] = [
    {
      id: "method",
      header: "Method",
      sort: (m) => m.label,
      render: (m) => <span className="whitespace-nowrap">{m.label}</span>,
    },
    {
      id: "verdict",
      header: "Verdict",
      value: (m) =>
        failuresOf(m)
          .map((f) => FAILURE[f])
          .join(", ") || "exact",
      render: (m) => {
        const failures = failuresOf(m);
        if (failures.length === 0) return <Badge tone="positive">✓ exact</Badge>;
        return failures.map((f) => (
          <Badge key={f} tone="warning">
            {FAILURE[f]}
          </Badge>
        ));
      },
    },
    ...data.factors.map((f) => ({
      id: f.id,
      header: f.label,
      align: "right" as const,
      sort: (m: MethodResult) => m.effects[f.id]?.value ?? null,
      format: "money" as const,
      render: (m: MethodResult) => (
        <Num num={m.effects[f.id]} unit="money" digits={0} direction="neutral" />
      ),
    })),
    ...(exits
      ? [
          {
            id: "entry_exit",
            header: "Entry/Exit",
            align: "right" as const,
            sort: (m: MethodResult) => m.entry_exit.value,
            format: "money" as const,
            render: (m: MethodResult) => (
              <Num num={m.entry_exit} unit="money" digits={0} direction="neutral" />
            ),
          },
        ]
      : []),
    {
      id: "residual",
      header: "Residual",
      align: "right",
      title: "What the effects leave unexplained: change − sum of the effects",
      sort: (m) => Math.abs(m.residual.value),
      value: (m) => m.residual.value,
      format: "money",
      render: (m) => (
        <Num num={m.residual} text={residual(m.residual.value, "money")} label="Residual" />
      ),
    },
    {
      id: "spread",
      header: "Order spread",
      title: `Largest difference between the ${Math.max(1, ...data.methods.map((m) => m.permutations))} factor orders, relative to |P0| + |P1|`,
      align: "right",
      sort: (m) => m.order_spread.value,
      format: "scientific",
      render: (m) => (
        <Num num={m.order_spread} text={smallText(m.order_spread.value)} label="Order spread" />
      ),
    },
    {
      id: "time",
      header: "Time",
      title: "Time of this call on the server",
      align: "right",
      sort: (m) => m.elapsed_us,
      format: "microseconds",
      render: (m) => byUnit(m.elapsed_us, "microseconds", { digits: 0 }),
    },
  ];
  return (
    <div className="space-y-4">
      <Chart
        option={option}
        height={data.methods.length * 42 + 80}
        label={`Relative residual and order spread of ${data.methods.length} methods on a logarithmic scale`}
      />
      <DataTable
        columns={columns}
        rows={data.methods}
        rowKey={(m) => m.method}
        caption={`Effects on ${data.metric_label} by method`}
        exportName="methods comparison"
      />
      <Notices notices={data.notices} />
    </div>
  );
}

const storedScope = (run: Run): ReportScope => ({
  stored: true,
  facts: [
    ["Stored run", run.run_id ?? "random scenarios"],
    ...(run.data_label ? [["Data", run.data_label] as [string, string]] : []),
    ...(run.run_at ? [["Run at", timestamp(run.run_at)] as [string, string]] : []),
  ],
});

/** Says that numbers were stored earlier and are not computed for the filters on screen. */
function StoredRun({ run }: { run: Run }) {
  return (
    <p className="text-xs text-ink-muted">
      <Badge>Stored run</Badge> {run.run_id ?? "random scenarios"}
      {run.data_label && ` · ${run.data_label}`}
      {run.run_at && ` · ${timestamp(run.run_at)}`} · does not follow the filters
    </p>
  );
}

function EventsPanel({ stored, run }: { stored: EventsRun; run: Run }) {
  const { meta } = useApp();
  const { events, target } = stored;
  const factorLabel = (id: string) => meta.factors.find((f) => f.id === id)?.label ?? id;
  const labels = new Map(events.map((e) => [e.event, `${e.event} · ${factorLabel(e.factor)}`]));
  const labelOf = (e: PlantedEvent) => labels.get(e.event) ?? e.event;
  const option = eventsOption(events, target, labelOf);
  const inside = events.filter((e) => e.withinTarget).length;
  const columns: Column<PlantedEvent>[] = [
    { id: "event", header: "Event", sort: labelOf, render: labelOf },
    {
      id: "metric",
      header: "Metric",
      sort: (e) => metricLabel(meta, e.metric),
      render: (e) => metricLabel(meta, e.metric),
    },
    {
      id: "months",
      header: "Months",
      sort: (e) => e.base,
      value: (e) => `${month(e.base)} → ${month(e.comparison)}`,
      render: (e) => `${month(e.base)} → ${month(e.comparison)}`,
    },
    {
      id: "planted",
      header: "Planted",
      align: "right",
      sort: (e) => e.planted,
      format: "money",
      render: (e) => byUnit(e.planted, "money", { digits: 0, signed: true }),
    },
    {
      id: "found",
      header: "Found",
      align: "right",
      sort: (e) => e.found,
      format: "money",
      render: (e) => byUnit(e.found, "money", { digits: 0, signed: true }),
    },
    {
      id: "error",
      header: "Error / total change",
      title: "The metric of E1: |found − planted| as a share of the change of the metric",
      align: "right",
      sort: (e) => e.error,
      format: "share",
      render: (e) => {
        const num = headline(run, `events[${events.indexOf(e)}].error`);
        return num ? <Num num={num} text={percent(e.error)} /> : percent(e.error);
      },
    },
    {
      id: "errorVsEffect",
      header: "Error / effect",
      align: "right",
      sort: (e) => e.errorVsEffect,
      format: "share",
      render: (e) => percent(e.errorVsEffect),
    },
    {
      id: "target",
      header: `Target ≤ ${percent(target, { digits: 0 })}`,
      value: (e) => (e.withinTarget ? "met" : "not met"),
      render: (e) =>
        e.withinTarget ? (
          <Badge tone="positive">✓ met</Badge>
        ) : (
          <Badge tone="warning">not met</Badge>
        ),
    },
  ];
  return (
    <Panel
      title="E1: planted vs found"
      hint={`The generator plants known events; the decomposition has to find them in noisy data. ${inside} of ${events.length} are inside the ${percent(target, { digits: 0 })} target.`}
    >
      <div className="space-y-4">
        <StoredRun run={run} />
        <Chart
          option={option}
          height={events.length * 46 + 70}
          label={`Planted and found effect of ${events.length} events`}
        />
        <DataTable
          columns={columns}
          rows={events}
          rowKey={(e) => e.event}
          caption="Planted events against found effects"
          exportName="e1 planted vs found"
          exportScope={storedScope(run)}
        />
      </div>
    </Panel>
  );
}

function ScenariosPanel({
  stored,
  run,
  labels,
}: {
  stored: MethodsRun;
  run: Run;
  labels: Map<string, string>;
}) {
  const labelOf = (m: MethodStats) => labels.get(m.method) ?? m.method;
  const columns: Column<MethodStats>[] = [
    { id: "method", header: "Method", sort: labelOf, render: labelOf },
    {
      id: "exact",
      header: "Exact scenarios",
      title: `Share of scenarios with a relative residual within ${smallText(stored.tolerance)}`,
      align: "right",
      sort: (m) => m.exactShare,
      format: "share",
      render: (m) => percent(m.exactShare, { digits: 2 }),
    },
    {
      id: "residual",
      header: "Largest residual",
      title: "Relative to |P0| + |P1|",
      align: "right",
      sort: (m) => m.maxResidual,
      format: "scientific",
      render: (m) => {
        const num = headline(run, `methods.${m.method}.relative_residual.max`);
        const text = ratioText(m.maxResidual);
        return num ? <Num num={num} text={text} /> : text;
      },
    },
    {
      id: "spread",
      header: "Largest order spread",
      align: "right",
      sort: (m) => m.maxSpread,
      format: "scientific",
      render: (m) => ratioText(m.maxSpread),
    },
    {
      id: "time",
      header: "Median time",
      align: "right",
      sort: (m) => m.medianUs,
      format: "microseconds",
      render: (m) => {
        const num = headline(run, `methods.${m.method}.microseconds_per_call.median`);
        const text = byUnit(m.medianUs, "microseconds");
        return num ? <Num num={num} text={text} /> : text;
      },
    },
  ];
  return (
    <Panel
      title="E3: the same check on random scenarios"
      hint={`${number(stored.scenarios)} random pairs of periods, so the result above is not luck of one pair.`}
    >
      <div className="space-y-4">
        <StoredRun run={run} />
        <DataTable
          columns={columns}
          rows={stored.methods}
          rowKey={(m) => m.method}
          caption="Methods on random scenarios"
          exportName="e3 random scenarios"
          exportScope={storedScope(run)}
        />
      </div>
    </Panel>
  );
}

function ExperimentCard({ experiment: e, runId }: { experiment: Experiment; runId?: string }) {
  const { search } = useLocation();
  const [file, setFile] = useState<string | null>(null);
  const run = e.runs.find((r) => r.file === file) ?? defaultRun(e.runs, runId);
  const live = e.status === "not_run" && e.id === "e2";
  return (
    <article className="flex flex-col rounded-card border border-line bg-surface p-4">
      <div className="flex items-start justify-between gap-2">
        <h3 className="font-medium">{e.title}</h3>
        <span className="flex shrink-0 gap-1">
          {run ? <Badge tone="accent">Stored run</Badge> : <Badge>Not run yet</Badge>}
        </span>
      </div>
      <p className="mt-1 text-xs text-ink-muted">{e.note}</p>
      {run && (
        <>
          <p className="mt-2 text-xs text-ink-muted">
            {run.run_id ?? "Random scenarios"}
            {run.run_at && ` · ${timestamp(run.run_at)}`}
          </p>
          {readEvents(run.payload) || readMethods(run.payload) ? (
            <p className="mt-2 text-sm">Shown in detail above.</p>
          ) : (
            <dl className="mt-2 grid grid-cols-[1fr_auto] gap-x-3 gap-y-1 text-sm">
              {run.headlines.map((h) => (
                <div key={h.path} className="contents">
                  <dt className="text-ink-muted">{h.label}</dt>
                  <dd className="text-right font-medium">
                    <Num
                      num={h.value}
                      unit={h.unit}
                      label={h.label}
                      // A residual of 7e-16 must not read as an exact 0.0 %.
                      {...(h.unit === "share" &&
                      h.value.value !== 0 &&
                      Math.abs(h.value.value) < 1e-6
                        ? { text: scientific(h.value.value) }
                        : {})}
                    />
                  </dd>
                </div>
              ))}
            </dl>
          )}
          {e.runs.length > 1 && (
            <div className="mt-3">
              <Select
                label={`${e.runs.length} runs`}
                value={run.file}
                options={e.runs.map((r) => ({ value: r.file, label: r.run_id ?? r.file }))}
                onChange={setFile}
              />
            </div>
          )}
        </>
      )}
      {live && (
        <Link
          to={{ pathname: PAGES.pit.path, search }}
          className="mt-3 inline-flex items-center gap-1 self-start rounded-xs text-sm font-medium text-accent hover:underline"
        >
          See it live on {PAGES.pit.label} <ArrowRight aria-hidden className="size-4" />
        </Link>
      )}
      {e.command && (
        <p className="mt-auto pt-3 text-xs text-ink-muted">
          Reproduce with <code className="font-mono text-ink">{e.command}</code>
        </p>
      )}
    </article>
  );
}

export function MethodsPage() {
  const { scope, url, periods } = useApp();
  const compare = useCompareQuery(scope);
  const benchmarks = useBenchmarksQuery(url.profile);
  const health = useHealthQuery(url.profile);
  const runId = health.data?.data["run_id"];
  const labels = new Map((compare.data?.methods ?? []).map((m) => [m.method, m.label]));

  return (
    <div className="space-y-5">
      <Panel
        title="Live comparison of methods"
        hint={`${compare.data?.metric_label ?? "The metric"}, ${period(periods.base_from, periods.base_to)} → ${period(periods.period_from, periods.period_to)}. A usable method keeps both bars left of the target line: nothing unexplained, and no dependence on the factor order.`}
      >
        <QueryState query={compare} height={480}>
          {(d) => <LiveComparison data={d} />}
        </QueryState>
      </Panel>
      <QueryState
        query={benchmarks}
        height={480}
        empty={(d) =>
          d.experiments.length === 0 && <EmptyState title="No experiments are registered" />
        }
      >
        {(d) => {
          const runs = d.experiments.flatMap((e) => defaultRun(e.runs, runId) ?? []);
          return (
            <div className="space-y-5">
              {runs.map((run) => {
                const events = readEvents(run.payload);
                if (events) return <EventsPanel key={run.file} stored={events} run={run} />;
                const methods = readMethods(run.payload);
                return methods ? (
                  <ScenariosPanel key={run.file} stored={methods} run={run} labels={labels} />
                ) : null;
              })}
              <section aria-labelledby="experiments">
                <h2 id="experiments" className="mb-3 font-display text-base font-semibold">
                  All experiments
                </h2>
                <div className="grid gap-4 md:grid-cols-2 2xl:grid-cols-3">
                  {d.experiments.map((e) => (
                    <ExperimentCard key={e.id} experiment={e} {...(runId ? { runId } : {})} />
                  ))}
                </div>
              </section>
            </div>
          );
        }}
      </QueryState>
    </div>
  );
}
