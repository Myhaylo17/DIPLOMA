/** A known period predicted from what was known before it, against what happened (ADR-0022). */
import { TriangleAlert } from "lucide-react";
import { type ReactNode, useMemo } from "react";
import { OUTCOMES } from "@/api/contract";
import { useBacktestQuery } from "@/api/queries";
import type {
  Backtest,
  BacktestOutcome,
  BacktestQuery,
  BacktestResponse,
  MetaSchema,
} from "@/api/types";
import { Badge } from "@/components/Badge";
import { Chart } from "@/components/chart/Chart";
import { ChartTable } from "@/components/ChartTable";
import { type Column, DataTable } from "@/components/DataTable";
import { Notices } from "@/components/Notices";
import { Num } from "@/components/Num";
import { Panel } from "@/components/Panel";
import { EmptyState, ErrorState, QueryState } from "@/components/QueryState";
import { Segmented } from "@/components/Segmented";
import { Button } from "@/components/ui/button";
import { addMonths, EMPTY, month, percent, period } from "@/lib/format";
import type { ReportScope } from "@/shell/useReport";
import { metricLabel, useApp, valueLabel } from "@/state/appContext";
import {
  ACTUAL,
  attributionHeight,
  attributionOption,
  FORECAST,
  monthsOption,
  POSITION_TEXT,
  positionOf,
} from "./charts";
import { HorizonPicker, MAX_MONTHS } from "./HorizonPicker";

/** A residual below a cent is float error, not something to warn about. */
const RESIDUAL_TOLERANCE = 0.005;
const WHOLE = "*";
/** The notice that stands next to the cards of an outcome with costs. */
const FROZEN = "frozen_cost_rates";

type Lever = Backtest["levers"][number];
type Elasticity = Backtest["elasticity"][number];
type Group = Backtest["groups"][number];
interface PanelProps {
  outcome: BacktestOutcome;
  label: string;
  scope: ReportScope;
}

interface TablePanelProps {
  result: Backtest;
  scope: ReportScope;
}

type MonthRow = BacktestOutcome["months"][number];

/** Outcomes the profile has; one without costs has only the first. */
const outcomesOf = (result: Backtest): BacktestOutcome[] =>
  OUTCOMES.flatMap((id) => {
    const outcome = result[id];
    return outcome ? [outcome] : [];
  });

const scopeOf = (data: BacktestResponse, result: Backtest): ReportScope => ({
  filters: {},
  facts: [
    ["Horizon", data.horizon ? period(data.horizon.start, data.horizon.end) : EMPTY],
    ["Base", period(result.base.start, result.base.end)],
    ["Training", period(result.training.start, result.training.end)],
  ],
});

function Question({ data }: { data: BacktestResponse | undefined }) {
  const { meta } = useApp();
  const result = data?.result;
  const synthetic = /synthetic/i.test(meta.profile.data_label);
  // An uploaded data set has no capacity to speak of.
  const { capacity_cap: capacity } = meta.capabilities;
  const horizon = data?.horizon;
  const facts: [string, ReactNode][] = [];
  if (horizon) facts.push(["Horizon", period(horizon.start, horizon.end)]);
  if (result) {
    facts.push(
      [
        "Base",
        <>
          {period(result.base.start, result.base.end)}
          <span className="text-ink-muted">
            {result.season_matched
              ? ", the same months of the year before"
              : ", the months right before the horizon"}
          </span>
        </>,
      ],
      ["Training", period(result.training.start, result.training.end)],
    );
  }
  return (
    <section aria-label="Question" className="border-l-4 border-accent pl-4">
      <h2 className="font-display text-lg font-semibold">
        Had we known {capacity ? "the prices and the capacity" : "the prices"} of{" "}
        {horizon ? period(horizon.start, horizon.end) : "a past period"}, would the simulator have
        predicted the result?
      </h2>
      <p className="mt-1 max-w-prose text-ink-muted">
        The model learns from the training period only and has not seen the horizon. It starts from
        the base period and is told what the horizon did to{" "}
        {capacity ? "prices and capacity" : "prices"}.
        {synthetic && " These data are synthetic, so this tests the method, not a market."}
      </p>
      {facts.length > 0 && (
        <dl className="mt-3 flex flex-wrap gap-x-8 gap-y-1 text-sm">
          {facts.map(([name, value]) => (
            <div key={name} className="flex gap-2">
              <dt className="text-ink-muted">{name}</dt>
              <dd className="font-medium">{value}</dd>
            </div>
          ))}
        </dl>
      )}
      {result && !result.season_matched && (
        <p role="note" className="mt-2 max-w-prose text-sm text-warning">
          <TriangleAlert aria-hidden className="mr-1 inline size-4 align-text-bottom" />
          There is no data for the same months a year earlier, so the base is the months right
          before the horizon and the season counts as part of the volume.
        </p>
      )}
    </section>
  );
}

function Card({ title, note, children }: { title: string; note: ReactNode; children: ReactNode }) {
  return (
    <section
      aria-label={title}
      className="panel min-w-0 rounded-card border border-line bg-surface shadow-card p-4"
    >
      <h2 className="text-sm text-ink-muted">{title}</h2>
      <div className="mt-1 font-display text-2xl leading-tight font-semibold">{children}</div>
      <p className="mt-1.5 text-xs text-ink-muted">{note}</p>
    </section>
  );
}

const biasWords = (bias: number): string => {
  if (bias > 0) return "The forecast was too high.";
  return bias < 0 ? "The forecast was too low." : "The forecast leaned neither way.";
};

function Cards({ outcome, label }: { outcome: BacktestOutcome; label: string }) {
  const {
    predicted,
    actual,
    error,
    wape,
    wape_cells: cells,
    bias,
    months_inside: inside,
    months_expected: expected,
  } = outcome;
  return (
    <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-6">
      <Card title={`${FORECAST}, ${label}`} note="What the model predicted for the horizon.">
        <Num num={predicted} unit="money" compact label={`${label}, forecast`} />
      </Card>
      <Card title={`${ACTUAL}, ${label}`} note="What happened.">
        <Num num={actual} unit="money" compact label={`${label}, actual`} />
      </Card>
      <Card title="Error" note="Actual minus forecast.">
        <Num
          num={error}
          unit="money"
          compact
          signed
          direction="neutral"
          label={`${label}, error`}
        />
      </Card>
      <Card
        title="WAPE"
        note={
          <>
            Monthly misses against the actual total. By segment and month:{" "}
            {cells ? <Num num={cells} unit="share" label="WAPE by segment and month" /> : EMPTY}
          </>
        }
      >
        {wape ? <Num num={wape} unit="share" label="WAPE" /> : EMPTY}
      </Card>
      <Card title="Bias" note={bias ? biasWords(bias.value) : "Undefined: the actual total is 0."}>
        {bias ? (
          <Num
            num={bias}
            text={percent(bias.value, { signed: true })}
            direction="neutral"
            label="Bias"
          />
        ) : (
          EMPTY
        )}
      </Card>
      <Card
        title="Months inside the 90 % interval"
        note={
          <>
            Months where the actual fell between the 5th and the 95th percentile. An interval that
            holds what it promises has about{" "}
            <Num num={expected} unit="count" digits={0} label="Months expected inside" /> of them.
          </>
        }
      >
        <Num num={inside} unit="count" label="Months inside the interval" />
        <span className="text-base font-normal text-ink-muted"> of {outcome.months.length}</span>
      </Card>
    </div>
  );
}

/** Why the profit of a replay can miss by far although nothing is broken: next to the error. */
function FrozenRates({ outcome, message }: { outcome: BacktestOutcome; message: string }) {
  const rates = outcome.terms.find((t) => t.id === "cost_drift");
  if (!rates) return null;
  return (
    <p
      role="note"
      className="max-w-prose rounded-card border border-line bg-surface shadow-card px-4 py-3 text-sm"
    >
      {message} It is worth{" "}
      <Num
        num={rates.value}
        unit="money"
        compact
        signed
        direction="neutral"
        label={`${rates.label}, term of the error`}
      />
      ; all terms together are{" "}
      <Num
        num={outcome.error}
        unit="money"
        compact
        signed
        direction="neutral"
        label="Error, all terms"
      />
      .
    </p>
  );
}

function MonthsPanel({ outcome, label, scope }: PanelProps) {
  const option = useMemo(() => monthsOption(outcome.months, label), [outcome.months, label]);
  const columns: Column<MonthRow>[] = [
    {
      id: "month",
      header: "Month",
      sort: (m) => m.month,
      format: "month",
      render: (m) => month(m.month),
    },
    {
      id: "forecast",
      header: FORECAST,
      align: "right",
      sort: (m) => m.predicted.value,
      format: "money",
      render: (m) => <Num num={m.predicted} unit="money" compact />,
    },
    {
      id: "low",
      header: "Interval, low",
      align: "right",
      sort: (m) => m.low.value,
      format: "money",
      render: (m) => <Num num={m.low} unit="money" compact />,
    },
    {
      id: "high",
      header: "Interval, high",
      align: "right",
      sort: (m) => m.high.value,
      format: "money",
      render: (m) => <Num num={m.high} unit="money" compact />,
    },
    {
      id: "actual",
      header: ACTUAL,
      align: "right",
      sort: (m) => m.actual.value,
      format: "money",
      render: (m) => <Num num={m.actual} unit="money" compact />,
    },
    {
      id: "position",
      header: "Against the interval",
      value: (m) => POSITION_TEXT[positionOf(m)],
      render: (m) => POSITION_TEXT[positionOf(m)],
    },
  ];
  return (
    <Panel
      title="Predicted vs Actual"
      hint={`${label} per month, forecast and actual with the 90 % interval of the forecast. A triangle marks a month outside the interval. The value axis does not start at zero.`}
    >
      <Chart
        option={option}
        height={340}
        label={`${label} per month: forecast, 90 % interval and actual`}
      />
      <ChartTable
        columns={columns}
        rows={outcome.months}
        rowKey={(m) => m.month}
        caption={`${label} per month, forecast and actual`}
        exportName={`predicted vs actual ${label}`}
        exportScope={scope}
      />
    </Panel>
  );
}

interface Step {
  id: string;
  label: string;
  num: BacktestOutcome["predicted"];
  kind: "level" | "term";
}

function AttributionPanel({ outcome, label, scope }: PanelProps) {
  const option = useMemo(() => attributionOption(outcome), [outcome]);
  const unexplained = Math.abs(outcome.residual.value) >= RESIDUAL_TOLERANCE;
  const steps: Step[] = [
    { id: "forecast", label: FORECAST, num: outcome.predicted, kind: "level" },
    ...outcome.terms.map((t): Step => ({ id: t.id, label: t.label, num: t.value, kind: "term" })),
    { id: "actual", label: ACTUAL, num: outcome.actual, kind: "level" },
  ];
  const columns: Column<Step>[] = [
    { id: "step", header: "Step", value: (s) => s.label, render: (s) => s.label },
    {
      id: "value",
      header: "Value",
      align: "right",
      sort: (s) => s.num.value,
      format: "money",
      render: (s) =>
        s.kind === "term" ? (
          <Num num={s.num} unit="money" compact direction="neutral" />
        ) : (
          <Num num={s.num} unit="money" compact />
        ),
    },
  ];
  return (
    <Panel
      title="Error Attribution"
      hint={`From the forecast to the actual ${label}. The terms add up to the error. Arrows and signs show direction only: a miss of a forecast is not a gain or a loss. The axis does not start at zero. Click a bar to see how it is computed.`}
    >
      <Chart
        option={option}
        height={attributionHeight(outcome)}
        label={`Forecast, the terms of the error and actual ${label}`}
      />
      {unexplained && (
        <p role="status" className="mt-2 flex items-center gap-1.5 text-sm text-warning">
          <TriangleAlert aria-hidden className="size-4" />
          The terms leave{" "}
          <Num
            num={outcome.residual}
            unit="money"
            signed
            label="Unexplained part of the error"
          />{" "}
          of the error unexplained.
        </p>
      )}
      <ChartTable
        columns={columns}
        rows={steps}
        rowKey={(s) => s.id}
        caption={`Forecast, the terms of the error and actual ${label}`}
        exportName={`error attribution ${label}`}
        exportScope={scope}
      />
    </Panel>
  );
}

function useGroupDimension(groups: string[]): string {
  const { meta } = useApp();
  return meta.dimensions.find((d) => groups.every((g) => d.values.includes(g)))?.id ?? "";
}

const groupName = (meta: ReturnType<typeof useApp>["meta"], dimension: string, group: string) =>
  dimension ? valueLabel(meta, dimension, group) : group;

function LeversPanel({ result, scope }: TablePanelProps) {
  const { meta } = useApp();
  const keyName = (l: Lever) => {
    if (l.key === WHOLE) return "All";
    const by = meta.whatif?.levers.find((x) => x.id === l.lever)?.by;
    return by ? valueLabel(meta, by, l.key) : l.key;
  };
  const columns: Column<Lever>[] = [
    { id: "lever", header: "Lever", sort: (l) => l.lever_label, render: (l) => l.lever_label },
    { id: "key", header: "Segment", sort: keyName, render: keyName },
    {
      id: "value",
      header: "Replayed change",
      title: "The change of the horizon against the base, held as one slider value for all months.",
      align: "right",
      sort: (l) => l.value?.value ?? null,
      format: "share",
      render: (l) =>
        l.value ? (
          <Num num={l.value} text={percent(l.value.value, { signed: true })} direction="neutral" />
        ) : (
          <span className="text-ink-muted">Not replayed: no data in both periods</span>
        ),
    },
    {
      id: "slider",
      header: "Slider range",
      value: (l) => (l.outside_slider ? "Outside the slider range" : "Inside"),
      render: (l) =>
        l.outside_slider ? <Badge tone="warning">Outside the slider range</Badge> : "Inside",
    },
    {
      id: "seen",
      header: "Seen in history",
      value: (l) => (l.extrapolated === null ? EMPTY : l.extrapolated ? "Extrapolated" : "Seen"),
      render: (l) => {
        if (l.extrapolated === null) return <span className="text-ink-muted">{EMPTY}</span>;
        return l.extrapolated ? <Badge tone="warning">Extrapolated</Badge> : "Seen";
      },
    },
  ];
  return (
    <Panel
      title="Replayed levers"
      hint="What the horizon did, handed to the model as lever values."
    >
      <DataTable
        columns={columns}
        rows={result.levers}
        rowKey={(l) => `${l.lever}:${l.key}`}
        caption="Changes of the horizon replayed as levers"
        exportName="replayed levers"
        exportScope={scope}
      />
    </Panel>
  );
}

const NOT_RELIABLE = "Not reliable";

function Reliability({ unmeasured }: { unmeasured: boolean }) {
  if (!unmeasured) return <span className="text-ink-muted">Measured</span>;
  return (
    <Badge tone="warning">
      <TriangleAlert aria-hidden className="size-3" />
      {NOT_RELIABLE}
    </Badge>
  );
}

function ElasticityPanel({ result, scope }: TablePanelProps) {
  const { meta } = useApp();
  const dimension = useGroupDimension(result.elasticity.map((e) => e.group));
  const range = (low: Elasticity["ci95_low"], high: Elasticity["ci95_high"]) => (
    <>
      <Num num={low} unit="elasticity" digits={2} /> to{" "}
      <Num num={high} unit="elasticity" digits={2} />
    </>
  );
  const columns: Column<Elasticity>[] = [
    {
      id: "group",
      header: dimension
        ? (meta.dimensions.find((d) => d.id === dimension)?.label ?? "Group")
        : "Group",
      sort: (e) => groupName(meta, dimension, e.group),
      value: (e) => groupName(meta, dimension, e.group),
      render: (e) => groupName(meta, dimension, e.group),
    },
    {
      id: "estimate",
      header: "Before the horizon",
      title: "Elasticity fitted on the training period.",
      align: "right",
      sort: (e) => e.estimate.value,
      format: "elasticity",
      render: (e) => <Num num={e.estimate} unit="elasticity" digits={2} />,
    },
    {
      id: "ci",
      header: "95 % interval",
      align: "right",
      sort: (e) => e.ci95_low.value,
      value: (e) => `${e.ci95_low.value.toFixed(2)} to ${e.ci95_high.value.toFixed(2)}`,
      render: (e) => range(e.ci95_low, e.ci95_high),
    },
    {
      id: "hindsight",
      header: "In hindsight",
      title: "Elasticity fitted with the horizon included; used only to split the error.",
      align: "right",
      sort: (e) => e.hindsight.value,
      format: "elasticity",
      render: (e) => <Num num={e.hindsight} unit="elasticity" digits={2} />,
    },
    {
      id: "hindsight_ci",
      header: "95 % interval ",
      align: "right",
      sort: (e) => e.hindsight_low.value,
      value: (e) => `${e.hindsight_low.value.toFixed(2)} to ${e.hindsight_high.value.toFixed(2)}`,
      render: (e) => range(e.hindsight_low, e.hindsight_high),
    },
    {
      id: "status",
      header: "Reading",
      value: (e) => (e.unmeasured ? NOT_RELIABLE : "Measured"),
      render: (e) => <Reliability unmeasured={e.unmeasured} />,
    },
  ];
  return (
    <Panel
      title="Elasticities before the horizon and in hindsight"
      hint="Where an interval contains 0, the split between volume and price for that group is not reliable."
    >
      <DataTable
        columns={columns}
        rows={result.elasticity}
        rowKey={(e) => e.group}
        caption="Elasticities before the horizon and in hindsight, with 95 % intervals"
        exportName="elasticities"
        exportScope={scope}
      />
    </Panel>
  );
}

function GroupsPanel({ result, scope }: TablePanelProps) {
  const { meta } = useApp();
  const dimension = useGroupDimension(result.groups.map((g) => g.group));
  const label = metricLabel(meta, result.revenue.output);
  const columns: Column<Group>[] = [
    {
      id: "group",
      header: dimension
        ? (meta.dimensions.find((d) => d.id === dimension)?.label ?? "Group")
        : "Group",
      sort: (g) => groupName(meta, dimension, g.group),
      value: (g) => groupName(meta, dimension, g.group),
      render: (g) => groupName(meta, dimension, g.group),
    },
    {
      id: "predicted",
      header: FORECAST,
      align: "right",
      sort: (g) => g.predicted.value,
      format: "money",
      render: (g) => <Num num={g.predicted} unit="money" compact />,
    },
    {
      id: "actual",
      header: ACTUAL,
      align: "right",
      sort: (g) => g.actual.value,
      format: "money",
      render: (g) => <Num num={g.actual} unit="money" compact />,
    },
    {
      id: "wape",
      header: "WAPE",
      align: "right",
      sort: (g) => g.wape?.value ?? null,
      format: "share",
      render: (g) => (g.wape ? <Num num={g.wape} unit="share" /> : EMPTY),
    },
    {
      id: "status",
      header: "Reading",
      value: (g) => (result.unmeasured.includes(g.group) ? NOT_RELIABLE : "Measured"),
      render: (g) => <Reliability unmeasured={result.unmeasured.includes(g.group)} />,
    },
  ];
  return (
    <Panel
      title="By group"
      hint={`${label} of each group over the horizon. WAPE here is over the months of the group.`}
    >
      <DataTable
        columns={columns}
        rows={result.groups}
        rowKey={(g) => g.group}
        caption={`${label} by group: forecast, actual and WAPE`}
        exportName="backtest by group"
        exportScope={scope}
      />
    </Panel>
  );
}

function Results({ data, result }: { data: BacktestResponse; result: Backtest }) {
  const { meta, url } = useApp();
  const outcomes = outcomesOf(result);
  const scope = scopeOf(data, result);
  const picked = url.get("outcome");
  const selected = outcomes.find((o) => o.output === picked) ?? outcomes[0];
  if (!selected) return null;
  const label = metricLabel(meta, selected.output);
  const frozen = data.notices.find((n) => n.code === FROZEN);
  return (
    <div className="space-y-4">
      {outcomes.length > 1 && (
        <div className="flex items-center gap-2">
          <span className="text-sm text-ink-muted">Show</span>
          <Segmented
            label="Outcome of the cards and the charts"
            value={selected.output}
            options={outcomes.map((o) => ({ value: o.output, label: metricLabel(meta, o.output) }))}
            onChange={(outcome) => {
              url.patch({ outcome });
            }}
          />
        </div>
      )}
      <Cards outcome={selected} label={label} />
      {frozen && <FrozenRates outcome={selected} message={frozen.message} />}
      <MonthsPanel outcome={selected} label={label} scope={scope} />
      <AttributionPanel outcome={selected} label={label} scope={scope} />
      <LeversPanel result={result} scope={scope} />
      <ElasticityPanel result={result} scope={scope} />
      <GroupsPanel result={result} scope={scope} />
      <Notices
        notices={data.notices.filter((n) => !["season_not_matched", FROZEN].includes(n.code))}
      />
    </div>
  );
}

function NotEnoughHistory({ data }: { data: BacktestResponse }) {
  return (
    <div className="space-y-3">
      <section
        aria-label="Not enough history"
        role="status"
        className="rounded-card border border-line bg-surface shadow-card"
      >
        <EmptyState title="There is not enough history to test the model on this horizon">
          {data.message ?? "The model cannot be fitted before the horizon."}
        </EmptyState>
      </section>
      <Notices notices={data.notices} />
    </div>
  );
}

function Failure({
  error,
  custom,
  onReset,
  onRetry,
}: {
  error: unknown;
  custom: boolean;
  onRetry: () => void;
  onReset: () => void;
}) {
  return (
    <div className="space-y-3">
      <ErrorState error={error} onRetry={onRetry} />
      {custom && (
        <Button onClick={onReset} variant="default">
          Back to the default horizon
        </Button>
      )}
    </div>
  );
}

/** The last months of the data, as many as a horizon may have: where the picker starts. */
function lastYear(meta: MetaSchema): { start: string; end: string } {
  const { first_month, months_end } = meta.data_span;
  const start = addMonths(months_end, -MAX_MONTHS);
  return { start: start < first_month ? first_month : start, end: months_end };
}

export function BacktestPage() {
  const { url, meta } = useApp();
  const from = url.get("backtest_from");
  const to = url.get("backtest_to");
  const custom = from !== undefined || to !== undefined;
  const brokenFilter = url.filters === null;
  const request: BacktestQuery = {
    ...(from ? { horizon_from: from } : {}),
    ...(to ? { horizon_to: to } : {}),
    ...(url.filtersText ? { filters: url.filtersText } : {}),
    ...(url.profile ? { profile: url.profile } : {}),
  };
  const query = useBacktestQuery(request, !brokenFilter);
  const data = query.data;
  const reset = () => {
    url.patch({ backtest_from: undefined, backtest_to: undefined });
  };

  // What the controls show: the link, else the horizon the API chose, else the last year.
  const shown = from && to ? { start: from, end: to } : (data?.horizon ?? lastYear(meta));
  return (
    <div className="space-y-4">
      <Question data={data} />
      <HorizonPicker
        key={`${shown.start}|${shown.end}`}
        meta={meta}
        value={shown}
        custom={custom}
        onApply={(start, end) => {
          url.patch({ backtest_from: start, backtest_to: end });
        }}
        onReset={reset}
      />
      {brokenFilter ? (
        <ErrorState
          error={new Error("The filter in this link cannot be read. Reset the filters.")}
        />
      ) : query.isError ? (
        <Failure
          error={query.error}
          custom={custom}
          onReset={reset}
          onRetry={() => void query.refetch()}
        />
      ) : (
        <QueryState query={query} height={640}>
          {(d) =>
            d.status === "ok" && d.result ? (
              <Results data={d} result={d.result} />
            ) : (
              <NotEnoughHistory data={d} />
            )
          }
        </QueryState>
      )}
    </div>
  );
}
