import { ArrowRight, TriangleAlert } from "lucide-react";
import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { OUTCOMES, type OutcomeId } from "@/api/contract";
import { useScenariosQuery } from "@/api/queries";
import type { Num as NumValue, Scenario } from "@/api/types";
import { Badge } from "@/components/Badge";
import { Chart } from "@/components/chart/Chart";
import { ChartTable } from "@/components/ChartTable";
import { type Column, DataTable } from "@/components/DataTable";
import { Num } from "@/components/Num";
import { Panel } from "@/components/Panel";
import { EmptyState, QueryState } from "@/components/QueryState";
import { Segmented } from "@/components/Segmented";
import { byUnit, EMPTY, exactPercent, probability, timestamp } from "@/lib/format";
import { cn } from "@/lib/utils";
import { PageActions } from "@/shell/PageActions";
import { PAGES } from "@/shell/pages";
import { filterText, type ReportScope } from "@/shell/useReport";
import { metricDirection, metricLabel, useApp } from "@/state/appContext";
import { ExecutiveReportButton } from "@/features/report/ExecutiveReportButton";
import { describeLevers, keyLabel } from "@/features/whatif/LeverPanel";
import { unmeasuredStatement } from "@/features/whatif/unmeasured";
import {
  byAge,
  filtersDiffer,
  LETTERS,
  leverRows,
  MAX_PICKED,
  pickScenarios,
  type Spread,
  spreadOf,
} from "./compare";
import { DUMBBELL_ROW, dumbbellOption, type DumbbellRow } from "./dumbbell";
import { RerunButton } from "./RerunButton";
import { ScenarioActions, ScenarioManager } from "./ScenarioManager";

interface Picked {
  letter: string;
  scenario: Scenario;
  spread: Spread | null;
}

/**
 * A number of a stored run. Explaining recomputes on today's data, so a run saved on other data
 * shows its number as it was stored, without a link that would answer with a different one.
 */
function Stored({
  num,
  scenario,
  label,
  signed = false,
  direction,
  className,
}: {
  num: NumValue;
  scenario: Scenario;
  label: string;
  signed?: boolean;
  direction?: "good-up" | "good-down" | "neutral";
  className?: string;
}) {
  if (scenario.stale) {
    return (
      <span className={className}>{byUnit(num.value, "money", { compact: true, signed })}</span>
    );
  }
  return (
    <Num
      num={num}
      unit="money"
      compact
      signed={signed}
      label={label}
      {...(direction ? { direction } : {})}
      {...(className ? { className } : {})}
    />
  );
}

function Chance({ picked }: { picked: Picked }) {
  const { spread, scenario } = picked;
  if (!spread?.probability) return EMPTY;
  const draws = scenario.result?.n_draws ?? 0;
  const text = probability(spread.probability.value, draws);
  return scenario.stale ? (
    text
  ) : (
    <Num num={spread.probability} text={text} label={`${scenario.name}, probability of a gain`} />
  );
}

/** Which saved scenarios to show: up to three, kept in the link. */
function Picker({
  all,
  picked,
  onChange,
}: {
  all: Scenario[];
  picked: Picked[];
  onChange: (ids: string[]) => void;
}) {
  const ids = picked.map((p) => p.scenario.id);
  return (
    <fieldset
      className="panel rounded-card border border-line bg-surface shadow-card p-3"
      data-print="hide"
    >
      <legend className="sr-only">Scenarios to compare</legend>
      <p className="mb-2 text-xs text-ink-muted">
        Saved scenarios: pick up to {MAX_PICKED}. {ids.length} picked.
      </p>
      <ul className="flex flex-wrap gap-2">
        {/* Oldest first, as the letters run. */}
        {byAge(all).map((s) => {
          const position = ids.indexOf(s.id);
          const on = position >= 0;
          return (
            <li
              key={s.id}
              className={cn(
                "flex max-w-full items-center rounded border pr-1",
                on ? "border-accent bg-accent-tint" : "border-line-strong/60",
              )}
            >
              <label className="flex min-w-0 items-center gap-2 py-1.5 pr-1 pl-2.5 text-sm">
                <input
                  type="checkbox"
                  className="size-4 accent-accent"
                  checked={on}
                  // At least one stays: an empty choice would mean "the newest three" again.
                  disabled={on ? ids.length === 1 : ids.length >= MAX_PICKED}
                  onChange={(e) => {
                    onChange(e.target.checked ? [...ids, s.id] : ids.filter((id) => id !== s.id));
                  }}
                />
                {on && <span className="font-semibold">{LETTERS[position]}</span>}
                <span className="min-w-0 wrap-anywhere">{s.name}</span>
                {s.stale && <Badge tone="warning">older data</Badge>}
              </label>
              <ScenarioActions scenario={s} />
            </li>
          );
        })}
      </ul>
    </fieldset>
  );
}

/** The report of stored runs: what each one was, not the filters and version on screen. */
function useStoredScope(picked: Picked[]): ReportScope {
  const { meta } = useApp();
  return {
    stored: true,
    facts: [
      ["Profile", `${meta.profile.label} · ${meta.profile.data_label}`],
      ...picked.map(({ letter, scenario: s }): [string, string] => [
        `Scenario ${letter}`,
        [
          s.name,
          describeLevers(meta, s.levers),
          `filters ${filterText(meta, s.filters)}`,
          `elasticity ${s.use_elasticity ? "on" : "off"}`,
          `saved ${timestamp(s.created_at)}`,
          `data ${s.data_version}`,
        ].join("; "),
      ]),
    ],
  };
}

function Card({
  picked,
  outcome,
  onRerun,
}: {
  picked: Picked;
  outcome: OutcomeId;
  onRerun: (saved: Scenario) => void;
}) {
  const { meta } = useApp();
  const { scenario: s, spread, letter } = picked;
  const label = metricLabel(meta, outcome);
  return (
    <section
      aria-label={`Scenario ${letter}: ${s.name}`}
      className="panel min-w-0 rounded-card border border-line bg-surface shadow-card p-4"
    >
      <h2 className="flex items-center gap-2 font-display text-base font-semibold">
        <span className="rounded-sm bg-accent px-1.5 text-sm text-white">{letter}</span>
        <span className="truncate">{s.name}</span>
      </h2>
      <p className="mt-1 text-xs text-ink-muted">{describeLevers(meta, s.levers)}</p>
      {spread ? (
        <>
          <p className="mt-3 text-xs text-ink-muted">Expected Δ {label}</p>
          <p className="font-display text-2xl leading-tight font-semibold">
            <Stored
              num={spread.median}
              scenario={s}
              signed
              direction={metricDirection(meta, outcome)}
              label={`${s.name}, expected change of ${label}`}
            />
          </p>
          <dl className="mt-3 grid grid-cols-[1fr_auto] gap-x-3 gap-y-1 text-sm">
            <dt className="text-ink-muted">Baseline</dt>
            <dd className="text-right">
              <Stored num={spread.baseline} scenario={s} label={`${s.name}, baseline ${label}`} />
            </dd>
            <dt className="text-ink-muted">P5 to P95</dt>
            <dd className="text-right">
              {spread.probability ? (
                <>
                  <Stored
                    num={spread.low}
                    scenario={s}
                    signed
                    label={`${s.name}, 5th percentile`}
                  />
                  {" to "}
                  <Stored
                    num={spread.high}
                    scenario={s}
                    signed
                    label={`${s.name}, 95th percentile`}
                  />
                </>
              ) : (
                "No spread"
              )}
            </dd>
            <dt className="text-ink-muted">P(Δ &gt; 0)</dt>
            <dd className="text-right">
              <Chance picked={picked} />
            </dd>
          </dl>
        </>
      ) : (
        <p className="mt-3 text-sm text-ink-muted">No stored result for this outcome.</p>
      )}
      <p className="mt-3 flex flex-wrap items-center gap-1.5 text-xs text-ink-muted">
        <Badge>{meta.profile.data_label}</Badge>
        {s.stale && <Badge tone="warning">Saved on older data</Badge>}
        {!s.use_elasticity && <Badge>Elasticity off</Badge>}
        {!s.stale && s.result && unmeasuredStatement(meta, s.result, s.levers) && (
          <Badge tone="warning">Reaction not measured</Badge>
        )}
        <span>Saved {timestamp(s.created_at)}</span>
      </p>
      <p className="mt-1 font-mono text-xs break-all text-ink-muted">data {s.data_version}</p>
      {s.stale && <RerunButton scenario={s} onSaved={onRerun} />}
    </section>
  );
}

interface MatrixRow {
  id: string;
  label: string;
  cells: string[];
  /** Rows that state a risk are set apart from the levers. */
  risk: boolean;
  warn: boolean[];
}

/** Levers against scenarios, then what can go wrong with each of them. */
function LeversAndRisks({ picked }: { picked: Picked[] }) {
  const { meta } = useApp();
  const scenarios = picked.map((p) => p.scenario);
  const scope = useStoredScope(picked);
  const leverLabel = (id: string) => meta.whatif?.levers.find((l) => l.id === id)?.label ?? id;
  const risk = (
    id: string,
    label: string,
    cell: (p: Picked) => string,
    warn: (p: Picked) => boolean,
  ): MatrixRow => ({ id, label, risk: true, cells: picked.map(cell), warn: picked.map(warn) });

  const rows: MatrixRow[] = [
    ...leverRows(scenarios).map(({ lever, key }) => ({
      id: `${lever}:${key}`,
      label: `${leverLabel(lever)} · ${keyLabel(meta, lever, key)}`,
      risk: false,
      warn: picked.map(() => false),
      cells: scenarios.map((s) => {
        const value = s.levers[lever]?.[key];
        return value === undefined ? EMPTY : exactPercent(value, { signed: true });
      }),
    })),
    risk(
      "loss",
      "Can end below the baseline (P5 < 0)",
      (p) => (p.spread ? (p.spread.low.value < 0 ? "Yes" : "No") : EMPTY),
      (p) => (p.spread?.low.value ?? 0) < 0,
    ),
    risk(
      "extrapolation",
      "Outside the price changes seen in history",
      (p) => (p.scenario.result?.extrapolation_risk ? "Yes, extrapolated" : "No"),
      (p) => Boolean(p.scenario.result?.extrapolation_risk),
    ),
    risk(
      "elasticity",
      "Customers react to the rate",
      (p) => (p.scenario.use_elasticity ? "Yes" : "No, assumed not to"),
      (p) => !p.scenario.use_elasticity,
    ),
    risk(
      "stale",
      "Data the result was computed on",
      (p) => (p.scenario.stale ? "Older" : "Current"),
      (p) => p.scenario.stale,
    ),
  ];

  const columns: Column<MatrixRow>[] = [
    {
      id: "what",
      header: "Lever or risk",
      value: (r) => r.label,
      render: (r) => <span className={r.risk ? "font-medium" : undefined}>{r.label}</span>,
    },
    ...picked.map(({ letter, scenario }, i) => ({
      id: scenario.id,
      header: `${letter}: ${scenario.name}`,
      align: "right" as const,
      value: (r: MatrixRow) => r.cells[i],
      render: (r: MatrixRow) =>
        r.warn[i] ? (
          <span className="inline-flex items-center gap-1 text-warning">
            <TriangleAlert aria-hidden className="size-3.5" />
            {r.cells[i]}
          </span>
        ) : (
          r.cells[i]
        ),
    })),
  ];

  return (
    <Panel
      title="Levers and risks"
      hint="What each scenario changes, and what to keep in mind before acting on it."
    >
      <DataTable
        columns={columns}
        rows={rows}
        rowKey={(r) => r.id}
        caption="Levers and risks by scenario"
        exportName="levers and risks"
        exportScope={scope}
      />
    </Panel>
  );
}

function Dumbbell({ picked, outcome }: { picked: Picked[]; outcome: OutcomeId }) {
  const { meta } = useApp();
  const label = metricLabel(meta, outcome);
  const rows = useMemo(
    () =>
      picked.flatMap((p): DumbbellRow[] =>
        p.spread
          ? [
              {
                name: `${p.letter} · ${p.scenario.name}`,
                spread: p.spread,
                stale: p.scenario.stale,
                draws: p.scenario.result?.n_draws ?? 0,
              },
            ]
          : [],
      ),
    [picked],
  );
  const option = useMemo(() => dumbbellOption(rows, label), [rows, label]);
  const scope = useStoredScope(picked);
  const money = (id: string, header: string, pick: (s: Spread) => NumValue): Column<Picked> => ({
    id,
    header,
    align: "right",
    sort: (p) => (p.spread ? pick(p.spread).value : null),
    format: "money",
    render: (p) =>
      p.spread ? (
        <Stored
          num={pick(p.spread)}
          scenario={p.scenario}
          signed={id !== "baseline"}
          label={`${p.scenario.name}, ${header}`}
        />
      ) : (
        EMPTY
      ),
  });
  const columns: Column<Picked>[] = [
    {
      id: "scenario",
      header: "Scenario",
      sort: (p) => p.letter,
      value: (p) => `${p.letter} · ${p.scenario.name}`,
      render: (p) => `${p.letter} · ${p.scenario.name}`,
    },
    money("baseline", "Baseline", (s) => s.baseline),
    money("median", "Median Δ", (s) => s.median),
    money("low", "P5 Δ", (s) => s.low),
    money("high", "P95 Δ", (s) => s.high),
    {
      id: "chance",
      header: "P(Δ > 0)",
      align: "right",
      sort: (p) => p.spread?.probability?.value ?? null,
      format: "share",
      render: (p) => <Chance picked={p} />,
    },
  ];
  return (
    <Panel
      title={`Dumbbell: Δ ${label}, P5–Median–P95 (90%)`}
      hint="The dashed line is no change against the baseline: whatever lies left of it is a loss."
    >
      <Chart
        option={option}
        height={(rows.length + 1) * DUMBBELL_ROW + 52}
        label={`Change of ${label} per scenario: 5th percentile, median and 95th percentile`}
      />
      <ChartTable
        columns={columns}
        rows={picked}
        rowKey={(p) => p.scenario.id}
        caption={`Change of ${label} by scenario`}
        exportName={`scenarios ${label}`}
        exportScope={scope}
      />
    </Panel>
  );
}

function Comparison({ all }: { all: Scenario[] }) {
  const { meta, url } = useApp();
  const { search } = useLocation();
  const fromLink = url.get("compare");
  const named = url.get("outcome");
  const { outcomes, outcome, picked } = useMemo(() => {
    const outcomes = OUTCOMES.filter((id) => all.some((s) => s.result?.[id]));
    // The last outcome is the bottom line: profit where the profile has costs.
    const outcome = outcomes.find((o) => o === named) ?? outcomes.at(-1) ?? OUTCOMES[0];
    const picked = pickScenarios(all, fromLink).map((scenario, i): Picked => ({
      letter: LETTERS[i] ?? "?",
      scenario,
      spread: spreadOf(scenario, outcome),
    }));
    return { outcomes, outcome, picked };
  }, [all, fromLink, named]);
  const letters = picked.map((p) => p.letter).join(" vs ");
  const [rerun, setRerun] = useState<string | null>(null);
  // The new run stands where the old one was; the old one stays in the list above, unticked.
  const replace = (old: Scenario, saved: Scenario) => {
    // The link comes first: it may name a run that the list has not loaded yet.
    const linked = fromLink?.split(",") ?? [];
    const ids = linked.includes(old.id) ? linked : picked.map((p) => p.scenario.id);
    url.patch({ compare: ids.map((id) => (id === old.id ? saved.id : id)).join(",") });
    setRerun(`${old.name} was run again on current data and saved as ${saved.name}.`);
  };
  // A run ends seconds after its click: it must change the link of that moment, not the one it
  // started from, and no link at all once the page is left. A layout effect, because a run may also
  // end between the new link on the screen and the effects after it.
  const latest = useRef<typeof replace | null>(null);
  useLayoutEffect(() => {
    latest.current = replace;
    return () => {
      latest.current = null;
    };
  });

  return (
    <div className="space-y-4">
      <Picker
        all={all}
        picked={picked}
        onChange={(ids) => {
          url.patch({ compare: ids.join(",") });
        }}
      />
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="font-display text-base font-semibold">Baseline vs {letters}</h2>
        {outcomes.length > 1 && (
          <Segmented
            label="Outcome to compare"
            value={outcome}
            options={outcomes.map((id) => ({ value: id, label: metricLabel(meta, id) }))}
            onChange={(id) => {
              url.patch({ outcome: id });
            }}
          />
        )}
        <Link
          to={{ pathname: PAGES.whatif.path, search }}
          className="ml-auto inline-flex items-center gap-1 rounded-xs text-sm font-medium text-accent hover:underline"
        >
          Build another scenario <ArrowRight aria-hidden className="size-4" />
        </Link>
      </div>
      {filtersDiffer(picked.map((p) => p.scenario)) && (
        <p
          role="status"
          className="flex items-center gap-2 rounded border border-warning/40 bg-warning-tint px-4 py-2 text-sm text-warning"
        >
          <TriangleAlert aria-hidden className="size-4 shrink-0" />
          These scenarios were saved with different filters: their baselines differ. Compare the
          changes, not the levels.
        </p>
      )}
      <p role="status" className="text-sm empty:hidden">
        {rerun}
      </p>
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {picked.map((p) => (
          <Card
            key={p.scenario.id}
            picked={p}
            outcome={outcome}
            onRerun={(saved) => {
              latest.current?.(p.scenario, saved);
            }}
          />
        ))}
      </div>
      <Dumbbell picked={picked} outcome={outcome} />
      <LeversAndRisks picked={picked} />
      <p className="max-w-prose text-xs text-ink-muted">
        Each result was stored when the scenario was saved. The intervals cover the uncertainty of
        the model, not every way the market can surprise.
      </p>
    </div>
  );
}

export function ScenarioComparisonPage() {
  const { url } = useApp();
  const { search } = useLocation();
  const query = useScenariosQuery(url.profile);
  return (
    <div className="space-y-4">
      <PageActions>
        <ExecutiveReportButton />
      </PageActions>
      <ScenarioManager>
        <QueryState
          query={query}
          height={480}
          empty={(d) =>
            d.scenarios.length === 0 && (
              <EmptyState title="No saved scenarios yet">
                Move a lever on the{" "}
                <Link
                  to={{ pathname: PAGES.whatif.path, search }}
                  className="rounded-xs font-medium text-accent hover:underline"
                >
                  {PAGES.whatif.label}
                </Link>{" "}
                and use “Save Scenario As...”. Two or three saved scenarios can be compared here.
              </EmptyState>
            )
          }
        >
          {(d) => <Comparison all={d.scenarios} />}
        </QueryState>
      </ScenarioManager>
    </div>
  );
}
