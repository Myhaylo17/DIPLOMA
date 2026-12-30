import { TriangleAlert } from "lucide-react";
import { type ReactNode, useId } from "react";
import { Link } from "react-router-dom";
import { OUTCOMES, type OutcomeId } from "@/api/contract";
import type { Simulation } from "@/api/queries";
import type { Outcome, WhatIfResponse } from "@/api/types";
import { Num } from "@/components/Num";
import { byUnit, EMPTY, number, probability, relativeChange } from "@/lib/format";
import { cn } from "@/lib/utils";
import { PAGES } from "@/shell/pages";
import { metricDirection, metricLabel, useApp } from "@/state/appContext";
import { focusRobustness, ROBUSTNESS_ID, robustnessRows } from "./RobustnessPanel";
import { UNMEASURED_COVERAGE, unmeasuredStatement } from "./unmeasured";

/** Outcomes the profile has; one without costs has only the first. */
export function outcomesOf(data: WhatIfResponse): { id: OutcomeId; outcome: Outcome }[] {
  return OUTCOMES.flatMap((id) => {
    const outcome = data[id];
    return outcome ? [{ id, outcome }] : [];
  });
}

export const interval = (outcome: Outcome, coverage: number) =>
  outcome.intervals.find((i) => i.coverage === coverage);

function Card({
  title,
  risky,
  note,
  flag,
  children,
}: {
  title: string;
  risky: boolean;
  note: ReactNode;
  /** Set when the figure rests on a price reaction that the data do not show. */
  flag: string | undefined;
  children: ReactNode;
}) {
  return (
    <section
      aria-label={title}
      className="panel relative min-w-0 overflow-hidden rounded-card border border-line bg-surface shadow-card p-4"
    >
      {risky && (
        <span aria-hidden className="extrapolated absolute inset-x-0 top-0 h-1.5 opacity-60" />
      )}
      <h2 className="text-sm text-ink-muted">{title}</h2>
      <div className="mt-1 font-display text-2xl leading-tight font-semibold">{children}</div>
      <p className="mt-1.5 text-xs text-ink-muted">{note}</p>
      {flag && (
        <p
          role="note"
          aria-describedby={flag}
          className="mt-2 inline-flex items-center gap-1 rounded-sm border border-warning/30 bg-warning-tint px-1.5 py-0.5 text-xs font-medium text-warning"
        >
          <TriangleAlert aria-hidden className="size-3.5" /> Reaction not measured
        </p>
      )}
    </section>
  );
}

/**
 * Above the cards: which part of the price effect the data cannot vouch for. The live region is
 * always there, so that a screen reader announces the text when it appears.
 */
function UnmeasuredBanner({
  id,
  statement,
  data,
}: {
  id: string;
  statement: string | null;
  data: Simulation;
}) {
  return (
    <div
      id={id}
      role="status"
      aria-label="Unmeasured reactions"
      className={
        statement ? "rounded-card border border-warning/40 bg-warning-tint px-4 py-3" : "sr-only"
      }
    >
      {statement && (
        <p className="flex items-start gap-2 text-sm text-warning">
          <TriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
          <span>
            <span className="font-medium">{statement}</span> {UNMEASURED_COVERAGE}
            {robustnessRows(data).length > 0 && (
              <>
                {" "}
                <a
                  href={`#${ROBUSTNESS_ID}`}
                  className="font-medium underline underline-offset-2"
                  onClick={(event) => {
                    event.preventDefault();
                    focusRobustness();
                  }}
                >
                  See the break-even below
                </a>
                .
              </>
            )}
          </span>
        </p>
      )}
    </div>
  );
}

const nothing = <span className="text-ink-muted">{EMPTY}</span>;

interface ResultCardsProps {
  data: Simulation;
  selected: OutcomeId;
  moved: boolean;
}

/** Four answers in one row: how much for each outcome, how wide, how likely. */
export function ResultCards({ data, selected, moved }: ResultCardsProps) {
  const { meta, url } = useApp();
  const bannerId = useId();
  const search = new URLSearchParams({
    ...(url.profile ? { profile: url.profile } : {}),
    ...(url.filtersText ? { filters: url.filtersText } : {}),
  }).toString();
  const outcomes = outcomesOf(data);
  const main = outcomes.find((o) => o.id === selected) ?? outcomes[0];
  if (!main) return null;
  const label = metricLabel(meta, main.id);
  const ci = interval(main.outcome, 0.95);
  const { uncertain } = main.outcome;
  // Without a spread the draws are one number, and a share of them would pose as a finding.
  const spread = moved && uncertain;
  const why = moved ? "every simulated year gives the same change" : "appears once a lever moves";
  const risky = data.extrapolation_risk;
  const money = { compact: true } as const;
  const statement = unmeasuredStatement(meta, data, data.request.levers ?? {});
  const flag = statement ? bannerId : undefined;

  return (
    <>
      <UnmeasuredBanner id={bannerId} statement={statement} data={data} />
      <div
        className={cn(
          "grid gap-1.5 sm:grid-cols-2",
          outcomes.length > 1 ? "2xl:grid-cols-4" : "2xl:grid-cols-3",
        )}
      >
        {outcomes.map(({ id, outcome }) => (
          <Card
            key={id}
            title={`Expected Δ ${metricLabel(meta, id)}`}
            risky={risky}
            flag={flag}
            note={
              <>
                {moved &&
                  `${relativeChange(outcome.median.value / outcome.baseline.value, outcome.baseline.value)} of a baseline of `}
                {!moved && "Baseline: "}
                <Num
                  num={outcome.baseline}
                  unit="money"
                  compact
                  label={`${metricLabel(meta, id)}, baseline`}
                />
              </>
            }
          >
            {moved ? (
              <Num
                num={outcome.median}
                unit="money"
                compact
                direction={metricDirection(meta, id)}
                label={`Expected change of ${metricLabel(meta, id)}`}
              />
            ) : (
              byUnit(0, "money", { digits: 0 })
            )}
          </Card>
        ))}
        <Card
          title={`95% CI, Δ ${label}`}
          risky={risky}
          flag={flag}
          note={
            spread ? (
              <>
                middle 95% of {number(data.n_draws)} simulated years;{" "}
                <Link
                  to={{ pathname: PAGES.backtest.path, search }}
                  className="text-accent underline underline-offset-2"
                >
                  how such intervals held in a past period
                </Link>
              </>
            ) : (
              why
            )
          }
        >
          {spread && ci ? (
            <span className="estimate -mx-1 inline-flex flex-wrap items-baseline gap-x-2 rounded-xs px-1 text-lg">
              <Num num={ci.low} unit="money" {...money} signed label="Lower bound" />
              <span className="text-sm font-normal text-ink-muted">to</span>
              <Num num={ci.high} unit="money" {...money} signed label="Upper bound" />
            </span>
          ) : (
            nothing
          )}
        </Card>
        <Card
          title={`Probability Δ ${label} > 0`}
          risky={risky}
          flag={flag}
          note={spread ? `share of simulated years in which ${label} grows` : why}
        >
          {spread ? (
            <Num
              num={main.outcome.probability_positive}
              text={probability(main.outcome.probability_positive.value, data.n_draws)}
              label={`Probability that ${label} grows`}
            />
          ) : (
            nothing
          )}
        </Card>
      </div>
    </>
  );
}
