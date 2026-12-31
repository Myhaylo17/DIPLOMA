import { useMemo } from "react";
import { type Simulation, useSimulateQuery } from "@/api/queries";
import { FAN_FIELD, OUTCOMES, type OutcomeId } from "@/api/contract";
import type { FanPoint, MetaSchema, WhatIfResponse } from "@/api/types";
import { Badge } from "@/components/Badge";
import { Chart } from "@/components/chart/Chart";
import { ChartTable } from "@/components/ChartTable";
import { type Column, DataTable } from "@/components/DataTable";
import { Notices } from "@/components/Notices";
import { Num } from "@/components/Num";
import { Panel } from "@/components/Panel";
import { ErrorState, QueryState } from "@/components/QueryState";
import { Segmented } from "@/components/Segmented";
import { Tray } from "@/components/Tray";
import { month, number, percent, period } from "@/lib/format";
import type { ReportScope } from "@/shell/useReport";
import { dimensionLabel, metricLabel, useApp, valueLabel, valueWithId } from "@/state/appContext";
import { encodeLevers, type Levers, parseLevers } from "@/state/urlState";
import { BacktestNote } from "./BacktestNote";
import { fanOption } from "./charts";
import { Extrapolated } from "./Extrapolated";
import { GoalSeekPanel } from "./GoalSeekPanel";
import { describeLevers, EVERYTHING, keyLabel, LeverPanel } from "./LeverPanel";
import { outcomesOf, ResultCards } from "./ResultCards";
import { elasticityDimension, RobustnessPanel } from "./RobustnessPanel";
import { SavedScenarios, SaveScenario } from "./Scenarios";
import { SurfacePanel } from "./SurfacePanel";
import { TornadoPanel } from "./TornadoPanel";
import { UNMEASURED_COVERAGE, unmeasuredStatement } from "./unmeasured";
import { useLeverDraft } from "./useLeverDraft";

function ExtrapolationBanner({ data }: { data: WhatIfResponse }) {
  const { meta } = useApp();
  const risky = data.extrapolation.filter((x) => x.extrapolation);
  if (!data.extrapolation_risk) return null;
  const range = (v: number) => percent(v, { signed: true });
  return (
    <Extrapolated announce>
      <ul className="mt-1 text-sm">
        {risky.map((x) => (
          <li key={`${x.lever}:${x.key}`}>
            {meta.whatif?.levers.find((l) => l.id === x.lever)?.label ?? x.lever}
            {x.key !== EVERYTHING && ` ${keyLabel(meta, x.lever, x.key)}`}{" "}
            <Num num={x.value} text={range(x.value.value)} label="Lever value" />, seen in history{" "}
            <Num num={x.range_low} text={range(x.range_low.value)} label="Lowest seen change" /> to{" "}
            <Num num={x.range_high} text={range(x.range_high.value)} label="Highest seen change" />.
            The intervals below do not cover this risk.
          </li>
        ))}
      </ul>
    </Extrapolated>
  );
}

type Elasticity = WhatIfResponse["elasticity"][number];

function ElasticityPanel({ data }: { data: WhatIfResponse }) {
  const { meta } = useApp();
  const dimension = elasticityDimension(meta, data);
  const reading = (e: Elasticity) => {
    if (e.ci95_high.value < 0) return "volume falls when the rate rises";
    return e.ci95_low.value > 0 ? "volume rises with the rate" : "CI includes 0";
  };
  const columns: Column<Elasticity>[] = [
    {
      id: "group",
      header: dimensionLabel(meta, dimension),
      sort: (e) => valueLabel(meta, dimension, e.group),
      value: (e) => valueWithId(meta, dimension, e.group),
      render: (e) => valueLabel(meta, dimension, e.group),
    },
    {
      id: "estimate",
      header: "Elasticity",
      title: "Change of volume in percent when the rate rises by 1 %",
      align: "right",
      sort: (e) => e.estimate.value,
      format: "elasticity",
      render: (e) => <Num num={e.estimate} unit="elasticity" digits={2} />,
    },
    {
      id: "low",
      header: "95% CI, low",
      align: "right",
      sort: (e) => e.ci95_low.value,
      format: "elasticity",
      render: (e) => <Num num={e.ci95_low} unit="elasticity" digits={2} />,
    },
    {
      id: "high",
      header: "95% CI, high",
      align: "right",
      sort: (e) => e.ci95_high.value,
      format: "elasticity",
      render: (e) => <Num num={e.ci95_high} unit="elasticity" digits={2} />,
    },
    {
      id: "note",
      header: "Reading",
      value: reading,
      render: (e) =>
        e.ci95_high.value < 0 ? (
          <span className="text-ink-muted">{reading(e)}</span>
        ) : (
          <Badge tone="warning">{reading(e)}</Badge>
        ),
    },
  ];
  return (
    <Panel
      title="Estimated elasticities"
      hint="How volume reacts to the rate. Where the interval includes 0, a rise looks free of volume loss: do not rely on it."
    >
      <DataTable
        columns={columns}
        rows={data.elasticity}
        rowKey={(e) => e.group}
        caption="Estimated elasticities with 95% intervals"
        exportName="elasticities"
        // The model is fitted on all segments, whatever the page is filtered by.
        exportScope={{
          filters: {},
          facts: [
            [
              "Fitted on",
              `${number(data.model.n_cells)} cells, ${period(data.model.window_start, data.model.window_end)}`,
            ],
          ],
        }}
      />
    </Panel>
  );
}

interface OutcomePanelProps {
  data: Simulation;
  selected: OutcomeId;
  label: string;
}

const reaction = (data: Simulation): [string, string] => [
  "Elasticity",
  data.use_elasticity ? "Customers react to the rate" : "Off",
];

/** The scenario behind the numbers: it belongs to the answer, not to sliders still in motion. */
const scenarioScope = (meta: MetaSchema, data: Simulation): ReportScope => {
  const facts: NonNullable<ReportScope["facts"]> = [
    ["Levers", describeLevers(meta, data.request.levers ?? {}, valueWithId)],
    reaction(data),
  ];
  const unmeasured = unmeasuredStatement(meta, data, data.request.levers ?? {});
  if (unmeasured) facts.push(["Not measured", `${unmeasured} ${UNMEASURED_COVERAGE}`]);
  return { filters: data.request.filters ?? {}, facts };
};

function FanPanel({ data, selected, label, moved }: OutcomePanelProps & { moved: boolean }) {
  const { meta } = useApp();
  const option = useMemo(
    // A chance only where the change differs between the draws.
    () => fanOption(data, selected, label, moved && (data[selected]?.uncertain ?? false)),
    [data, selected, label, moved],
  );
  const level = (id: string, header: string): Column<FanPoint> => ({
    id,
    header,
    align: "right",
    sort: (p) => p.level[id]?.value ?? null,
    format: "money",
    render: (p) => <Num num={p.level[id]} unit="money" compact />,
  });
  const columns: Column<FanPoint>[] = [
    {
      id: "month",
      header: "Month",
      sort: (p) => p.month,
      format: "month",
      render: (p) => month(p.month),
    },
    {
      id: "baseline",
      header: "Baseline",
      align: "right",
      sort: (p) => p.baseline.value,
      format: "money",
      render: (p) => <Num num={p.baseline} unit="money" compact />,
    },
    level("0.5", "Median"),
    level("0.25", "50%, low"),
    level("0.75", "50%, high"),
    level("0.025", "95%, low"),
    level("0.975", "95%, high"),
  ];
  return (
    <Panel
      title="Forecast Fan Chart"
      hint={`${label} per month with 50% and 95% intervals. The value axis does not start at zero.`}
    >
      <Chart
        option={option}
        height={320}
        label={`${label} per month: median, 50% and 95% intervals and the baseline`}
      />
      <ChartTable
        columns={columns}
        rows={data[FAN_FIELD[selected]] ?? []}
        rowKey={(p) => p.month}
        caption={`${label} per month`}
        exportName={`forecast ${label}`}
        exportScope={scenarioScope(meta, data)}
      />
    </Panel>
  );
}

/** What nothing checks about the levers of the scenario: said next to the result, not below it. */
const UNCHECKED = ["no_observed_range", "capacity_keeps_demand"];

interface ResultsProps {
  data: Simulation;
  moved: boolean;
  draft: Levers;
  onMove: (lever: string, key: string, value: number) => void;
  onSet: (levers: Levers) => void;
}

function Results({ data, moved, draft, onMove, onSet }: ResultsProps) {
  const { meta, url } = useApp();
  const outcomes = outcomesOf(data);
  const picked = url.get("outcome");
  const selected = outcomes.find((o) => o.id === picked)?.id ?? outcomes.at(-1)?.id ?? OUTCOMES[0];
  const label = metricLabel(meta, selected);

  return (
    <div className="space-y-4">
      <ExtrapolationBanner data={data} />
      {!moved && (
        <p role="status" className="rounded border border-line bg-surface px-4 py-3">
          <span className="font-medium">No levers moved.</span>{" "}
          <span className="text-ink-muted">
            The forecast equals the baseline. The tornado chart below shows which lever matters
            most.
          </span>
        </p>
      )}
      <Tray
        title="Executive Verdict"
        hint="What the scenario is expected to bring, and whether the data support it."
        actions={
          outcomes.length > 1 && (
            <div className="flex items-center gap-2">
              <span className="text-sm text-ink-muted">Show</span>
              <Segmented
                label="Outcome of the interval, the probability and the charts"
                value={selected}
                options={outcomes.map(({ id }) => ({ value: id, label: metricLabel(meta, id) }))}
                onChange={(outcome) => {
                  url.patch({ outcome });
                }}
              />
            </div>
          )
        }
      >
        <ResultCards data={data} selected={selected} moved={moved} />
        <BacktestNote outcome={selected} />
        <Notices notices={data.notices.filter((n) => UNCHECKED.includes(n.code))} />
        <RobustnessPanel data={data} exportScope={scenarioScope(meta, data)} />
      </Tray>
      <Tray
        title="Stochastic Projections"
        hint="How the outcome may spread over the months, and what drives it."
      >
        <FanPanel data={data} selected={selected} label={label} moved={moved} />
        <TornadoPanel
          data={data}
          selected={selected}
          label={label}
          step={meta.whatif?.tornado_step ?? 0}
          reaction={reaction(data)}
        />
        {data.use_elasticity && <ElasticityPanel data={data} />}
        <section className="rounded-card border border-line bg-surface shadow-card px-4 py-3 text-sm">
          <h2 className="font-medium">How to read the intervals</h2>
          <p className="mt-1 max-w-prose text-ink-muted">
            They are conditional on the model and its data: they cover the uncertainty of the
            estimate and monthly noise, not every way the real market can surprise. The model was
            fitted on {number(data.model.n_cells)} cells of{" "}
            {period(data.model.window_start, data.model.window_end)}. The seed is derived from the
            lever values, so the same levers always give the same numbers.
          </p>
        </section>
      </Tray>
      <Tray
        title="Decision Solver"
        hint="From a wanted result back to the levers, and where a pair of levers stops paying off."
      >
        <GoalSeekPanel data={data} draft={draft} onApply={onSet} />
        <SurfacePanel data={data} outcome={selected} draft={draft} onMove={onMove} />
      </Tray>
      {/* The banner above already says this one, with the numbers. */}
      <Notices
        notices={data.notices.filter((n) => !["extrapolation_risk", ...UNCHECKED].includes(n.code))}
      />
    </div>
  );
}

export function WhatIfPage() {
  const { url } = useApp();
  const { draft, applied, move, reset, set, pending } = useLeverDraft();
  const useElasticity = url.get("elasticity") !== "0";
  const levers = useMemo(() => parseLevers(applied), [applied]);
  const request = { filters: url.filters ?? {}, levers, use_elasticity: useElasticity };
  const query = useSimulateQuery(url.profile, request);
  const moved = encodeLevers(levers) !== undefined;
  const brokenFilter = url.filters === null;

  return (
    <div className="grid items-start gap-4 lg:grid-cols-[22rem_minmax(0,1fr)]">
      <div className="space-y-3 lg:sticky lg:top-16 lg:max-h-[calc(100vh-5rem)] lg:overflow-y-auto">
        <LeverPanel
          draft={draft}
          extrapolation={query.data?.extrapolation ?? []}
          useElasticity={useElasticity}
          onMove={move}
          onReset={reset}
          onElasticity={(on) => {
            url.patch({ elasticity: on ? undefined : "0" });
          }}
        />
        <SaveScenario
          request={request}
          disabled={!moved || pending || brokenFilter || !query.isSuccess}
          // The old answer is still on screen: a run saved now would not be the one that is read.
          updating={query.isFetching || query.isPlaceholderData}
        />
      </div>
      <div className="min-w-0 space-y-4">
        {brokenFilter ? (
          // Without this the page would quietly answer for all segments.
          <ErrorState
            error={new Error("The filter in this link cannot be read. Reset the filters.")}
          />
        ) : (
          <QueryState query={query} height={640}>
            {(d) => (
              <Results
                data={d}
                moved={encodeLevers(d.request.levers ?? {}) !== undefined}
                draft={draft}
                onMove={move}
                onSet={set}
              />
            )}
          </QueryState>
        )}
        <SavedScenarios />
      </div>
    </div>
  );
}
