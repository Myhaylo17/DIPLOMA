import { useMemo } from "react";
import { useBridgeQuery } from "@/api/queries";
import type { BridgeQuery, BridgeResponse, BridgeStep, MetaSchema } from "@/api/types";
import { Chart } from "@/components/chart/Chart";
import { type Column, DataTable } from "@/components/DataTable";
import { Notices } from "@/components/Notices";
import { Num } from "@/components/Num";
import { Panel } from "@/components/Panel";
import { EmptyState, QueryState } from "@/components/QueryState";
import { Segmented } from "@/components/Segmented";
import { Select } from "@/components/Select";
import { addMonths, month, period, residual } from "@/lib/format";
import { metricDirection, useApp } from "@/state/appContext";
import { type AuditPeriod, defaultBridgeRange } from "@/state/urlState";
import { bridgeOption, bridgeParts, worstResidual } from "./bridge";

const STEPS = [
  { value: "mom", label: "Month before" },
  { value: "yoy", label: "Same month last year" },
];
/** The API refuses a longer range. */
const MAX_MONTHS = 36;

export function monthsBetween(from: string, to: string): string[] {
  const out: string[] = [];
  for (let m = from; m < to; m = addMonths(m, 1)) out.push(m);
  return out;
}

/** A new end of the range; the other end follows when they would cross or be too far apart. */
export function moveRange(range: AuditPeriod, end: "first" | "last", picked: string): AuditPeriod {
  if (end === "first") {
    const furthest = addMonths(picked, MAX_MONTHS);
    const to = range.period_to > picked ? range.period_to : addMonths(picked, 1);
    return { period_from: picked, period_to: to > furthest ? furthest : to };
  }
  const period_to = addMonths(picked, 1);
  const furthest = addMonths(period_to, -MAX_MONTHS);
  const from = range.period_from <= picked ? range.period_from : picked;
  return { period_from: from < furthest ? furthest : from, period_to };
}

function Controls({ meta, range, step }: { meta: MetaSchema; range: AuditPeriod; step: string }) {
  const { url } = useApp();
  const { first_month, months_end } = meta.data_span;
  const options = monthsBetween(first_month, months_end)
    .reverse()
    .map((m) => ({ value: m, label: month(m) }));
  const pick = (end: "first" | "last") => (picked: string) => {
    const next = moveRange(range, end, picked);
    url.patch({ bridge_from: next.period_from, bridge_to: next.period_to });
  };
  const standard = meta.zero_modes[0]?.id;
  return (
    <div className="flex flex-wrap items-center gap-2" data-print="hide">
      <Select
        label="First month"
        value={range.period_from}
        options={options}
        onChange={pick("first")}
      />
      <Select
        label="Last month"
        value={addMonths(range.period_to, -1)}
        options={options}
        onChange={pick("last")}
      />
      <Segmented
        label="Compare each month with"
        value={step}
        options={STEPS}
        onChange={(next) => {
          url.patch({ step: next === "yoy" ? next : undefined });
        }}
      />
      {standard && (
        <Segmented
          label="Treatment of zero segments"
          value={url.zeroMode ?? standard}
          options={meta.zero_modes.map((m) => ({ value: m.id, label: m.label }))}
          onChange={(id) => {
            url.patch({ zero_mode: id === standard ? undefined : id });
          }}
        />
      )}
    </div>
  );
}

/** First value + chained effects = last value. */
function ChainPanel({ data }: { data: BridgeResponse }) {
  const { meta } = useApp();
  const { totals, steps } = data;
  const [first, last] = [steps[0], steps.at(-1)];
  if (!totals || !first || !last) return null;
  const direction = metricDirection(meta, data.metric_id);
  const effects = data.factors.map((f) => ({
    id: f.id,
    label: f.label,
    num: totals.effects[f.id],
  }));
  if (totals.entry_exit.value !== 0) {
    effects.push({ id: "entry_exit", label: "Entry/Exit", num: totals.entry_exit });
  }
  return (
    <Panel
      title="Sum over the range"
      hint={`The monthly changes add up from ${month(first.base.start)} to ${month(last.comparison.start)}.`}
    >
      <dl className="flex flex-wrap gap-x-8 gap-y-3">
        <div>
          <dt className="text-xs text-ink-muted">{month(first.base.start)}</dt>
          <dd className="text-lg font-semibold">
            <Num num={totals.base_value} unit={data.unit} compact label="First value" />
          </dd>
        </div>
        {effects.map((e) => (
          <div key={e.id}>
            <dt className="text-xs text-ink-muted">{e.label}</dt>
            <dd className="text-lg">
              <Num num={e.num} unit={data.unit} compact signed label={`${e.label}, sum`} />
            </dd>
          </div>
        ))}
        <div>
          <dt className="text-xs text-ink-muted">{month(last.comparison.start)}</dt>
          <dd className="text-lg font-semibold">
            <Num num={totals.comparison_value} unit={data.unit} compact label="Last value" />
          </dd>
        </div>
        <div>
          <dt className="text-xs text-ink-muted">Net change</dt>
          <dd className="text-lg font-semibold">
            <Num
              num={totals.change}
              unit={data.unit}
              compact
              direction={direction}
              label="Net change"
            />
          </dd>
        </div>
      </dl>
      <p className="mt-3 max-w-prose text-xs text-ink-muted">
        These are chained effects: they follow the path through every month. A comparison of only
        the first and the last month splits the same net change differently.
      </p>
    </Panel>
  );
}

function Bridge({ data, range }: { data: BridgeResponse; range: AuditPeriod }) {
  const { meta, url } = useApp();
  const order = useMemo(() => meta.factors.map((f) => f.id), [meta]);
  const parts = useMemo(() => bridgeParts(data, order), [data, order]);
  const option = useMemo(() => bridgeOption(data, parts), [data, parts]);
  const direction = metricDirection(meta, data.metric_id);
  const worst = worstResidual(data);
  const against = data.step === "yoy" ? "the same month of the year before" : "the month before";
  const openPair = (step: BridgeStep) => {
    url.patch({
      view: undefined,
      base_from: step.base.start,
      base_to: step.base.end,
      period_from: step.comparison.start,
      period_to: step.comparison.end,
    });
  };
  const money = (
    id: string,
    header: string,
    pick: (s: BridgeStep) => BridgeStep["change"] | undefined,
    signed: boolean,
  ): Column<BridgeStep> => ({
    id,
    header,
    align: "right",
    sort: (s) => pick(s)?.value ?? null,
    format: "money",
    render: (s) => <Num num={pick(s)} unit={data.unit} compact signed={signed} />,
  });
  const columns: Column<BridgeStep>[] = [
    {
      id: "month",
      header: "Month",
      sort: (s) => s.comparison.start,
      format: "month",
      render: (s) => (
        <button
          type="button"
          aria-label={`Open ${month(s.base.start)} to ${month(s.comparison.start)}`}
          className="rounded-xs whitespace-nowrap text-accent hover:underline"
          onClick={() => {
            openPair(s);
          }}
        >
          {month(s.comparison.start)}
        </button>
      ),
    },
    {
      id: "base_month",
      header: "Against",
      sort: (s) => s.base.start,
      format: "month",
      render: (s) => <span className="whitespace-nowrap">{month(s.base.start)}</span>,
    },
    {
      id: "change",
      header: "Net change",
      align: "right",
      sort: (s) => s.change.value,
      format: "money",
      render: (s) => <Num num={s.change} unit={data.unit} compact direction={direction} />,
    },
    ...data.factors.map((f) => money(f.id, f.label, (s) => s.effects[f.id], true)),
    ...(parts.some((p) => p.id === "entry_exit")
      ? [money("entry_exit", "Entry/Exit", (s) => s.entry_exit, true)]
      : []),
    money("value", data.metric_label, (s) => s.comparison_value, false),
  ];
  return (
    <div className="space-y-5">
      <Panel
        title="Factor bridge"
        hint={`What each factor added to the change of every month against ${against}. Click a month to open its full decomposition.`}
      >
        <Chart
          option={option}
          height={360}
          label={`${data.metric_label}: factor effects per month against ${against}, with the net change`}
          onSelect={(event) => {
            const step = data.steps[event.dataIndex];
            if (step) openPair(step);
          }}
        />
        {worst && (
          <p className="mt-2 text-xs text-ink-muted" data-testid="bridge-residual">
            Largest residual of a month:{" "}
            <Num num={worst} text={residual(worst.value, data.unit)} label="Largest residual" />
          </p>
        )}
      </Panel>
      {data.totals ? (
        <ChainPanel data={data} />
      ) : (
        <p className="text-sm text-ink-muted">
          No sum is shown: year-over-year changes of neighbouring months overlap, so they do not add
          up to anything.
        </p>
      )}
      <Panel title="Effects by month" hint="Open a month to see its tree and segments.">
        <DataTable
          columns={columns}
          rows={data.steps}
          rowKey={(s) => s.comparison.start}
          caption={`Factor effects on ${data.metric_label} by month`}
          maxHeight={480}
          exportName={`bridge ${data.metric_label}`}
          exportScope={{
            range: period(range.period_from, range.period_to),
            facts: [
              ["Each month against", against],
              ["Zero segments", meta.zero_modes.find((m) => m.id === data.zero_mode)?.label ?? ""],
            ],
          }}
        />
      </Panel>
      <Notices notices={data.notices} />
    </div>
  );
}

/** The decomposition of every month of a range (ADR-0020, F3). */
export function BridgeView() {
  const { meta, scope, url } = useApp();
  const range = url.bridgeRange ?? defaultBridgeRange(meta);
  const step = url.get("step") === "yoy" ? "yoy" : "mom";
  const query = useBridgeQuery({
    metric_id: scope.metric_id,
    ...(scope.filters ? { filters: scope.filters } : {}),
    ...(scope.profile ? { profile: scope.profile } : {}),
    ...(url.zeroMode ? { zero_mode: url.zeroMode as NonNullable<BridgeQuery["zero_mode"]> } : {}),
    ...range,
    step,
  });
  return (
    <div className="space-y-5">
      <Controls meta={meta} range={range} step={step} />
      <QueryState
        query={query}
        height={560}
        empty={(d) =>
          d.steps.length === 0 && (
            <EmptyState title="No month can be compared">
              {step === "yoy"
                ? "The data have no month a year before this range. Compare with the month before, or choose later months."
                : "The first month of the data has nothing before it. Choose a longer range."}
            </EmptyState>
          )
        }
      >
        {(d) => (
          <Bridge data={d} range={{ period_from: d.period.start, period_to: d.period.end }} />
        )}
      </QueryState>
    </div>
  );
}
