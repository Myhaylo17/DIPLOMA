import type { MetaSchema, WhatIfResponse } from "@/api/types";
import { Badge, type Tone } from "@/components/Badge";
import { ChartTable } from "@/components/ChartTable";
import type { Column } from "@/components/DataTable";
import { Num } from "@/components/Num";
import { Panel } from "@/components/Panel";
import { EMPTY, number, percent } from "@/lib/format";
import type { ReportScope } from "@/shell/useReport";
import {
  dimensionLabel,
  metricDirection,
  metricLabel,
  useApp,
  valueLabel,
  valueWithId,
} from "@/state/appContext";

type Robustness = WhatIfResponse["robustness"][number];
type Elasticity = WhatIfResponse["elasticity"][number];
export type RobustnessRow = Robustness & { elasticity: Elasticity };

/** Elasticities are estimated per value of the dimension that rate levers use. */
export function elasticityDimension(meta: MetaSchema, data: WhatIfResponse): string {
  const by = meta.whatif?.levers.find((l) => data.extrapolation.some((x) => x.lever === l.id))?.by;
  return (
    by ??
    meta.dimensions.find((d) => data.elasticity.every((e) => d.values.includes(e.group)))?.id ??
    ""
  );
}

export const VERDICTS: Record<Robustness["verdict"], { label: string; tone: Tone }> = {
  holds: { label: "Pays off", tone: "positive" },
  undecided: { label: "Undecided", tone: "warning" },
  fails: { label: "Does not pay off", tone: "negative" },
  unmeasured: { label: "Reaction not measured", tone: "warning" },
};

export function robustnessRows(data: WhatIfResponse): RobustnessRow[] {
  return data.robustness.flatMap((r) => {
    const elasticity = data.elasticity.find((e) => e.group === r.group);
    return elasticity ? [{ ...r, elasticity }] : [];
  });
}

/**
 * Common axis of the scales: every interval, 0 and the break-evens that are near them. A break-even
 * far away would squeeze the intervals to a dot; the sentence still names it.
 */
export function scaleDomain(rows: RobustnessRow[]): [number, number] {
  const ends = rows.flatMap((r) => [r.elasticity.ci95_low.value, r.elasticity.ci95_high.value]);
  const low = Math.min(0, ...ends);
  const high = Math.max(0, ...ends);
  const reach = high - low || 1;
  const near = rows
    .flatMap((r) => r.break_even.map((b) => b.value))
    .filter((b) => b > low - reach && b < high + reach);
  const from = Math.min(low, ...near);
  const to = Math.max(high, ...near);
  const pad = (to - from || 1) * 0.05;
  return [from - pad, to + pad];
}

/** Stretches of the axis on which the change gains or loses. */
export function stretches(
  r: Pick<Robustness, "break_even" | "gains_below">,
  [from, to]: [number, number],
): { from: number; to: number; gains: boolean }[] {
  const inside = r.break_even.map((b) => b.value).filter((b) => b > from && b < to);
  const before = r.break_even.filter((b) => b.value <= from).length;
  const first = before % 2 === 0 ? r.gains_below : !r.gains_below;
  const edges = [from, ...inside, to];
  return edges
    .slice(1)
    .map((end, i) => ({ from: edges[i] ?? from, to: end, gains: i % 2 === 0 ? first : !first }));
}

function Scale({ row, domain }: { row: RobustnessRow; domain: [number, number] }) {
  const at = (v: number) => `${((v - domain[0]) / (domain[1] - domain[0])) * 100}%`;
  const width = (a: number, b: number) => `${((b - a) / (domain[1] - domain[0])) * 100}%`;
  const { estimate, ci95_low: low, ci95_high: high } = row.elasticity;
  return (
    // The sentence and the table say the same in words.
    <div aria-hidden className="relative h-7 overflow-hidden rounded-xs">
      {stretches(row, domain).map((s) => (
        <span
          key={s.from}
          className={`absolute inset-y-0 ${s.gains ? "bg-positive-tint" : "bg-negative-tint"}`}
          style={{ left: at(s.from), width: width(s.from, s.to) }}
        />
      ))}
      <span className="absolute inset-y-0 w-px bg-ink-muted/50" style={{ left: at(0) }} />
      <span
        className="absolute top-1/2 h-1 -translate-y-1/2 rounded-full bg-accent"
        style={{ left: at(low.value), width: width(low.value, high.value) }}
      />
      <span
        className="absolute top-1/2 size-2.5 -translate-1/2 rounded-full border-2 border-surface bg-accent"
        style={{ left: at(estimate.value) }}
      />
      {row.break_even
        .filter((b) => b.value > domain[0] && b.value < domain[1])
        .map((b) => (
          <span
            key={b.explain_key}
            className="absolute inset-y-0 w-0.5 -translate-x-1/2 bg-ink"
            style={{ left: at(b.value) }}
          />
        ))}
    </div>
  );
}

function BreakEvens({ row }: { row: RobustnessRow }) {
  return row.break_even.map((b, i) => (
    <span key={b.explain_key}>
      {i > 0 && ", "}
      <Num num={b} unit="elasticity" digits={2} label="Break-even elasticity" />
    </span>
  ));
}

/** Where the change pays off, in one clause. */
function Condition({ row }: { row: RobustnessRow }) {
  const [only, another] = row.break_even;
  if (!only) {
    return <>No reaction of volume changes this: {row.gains_below ? "it gains" : "it loses"}.</>;
  }
  if (another) {
    return (
      <>
        It turns between gain and loss at elasticities of <BreakEvens row={row} />.
      </>
    );
  }
  return (
    <>
      It pays off only while the elasticity stays {row.gains_below ? "below" : "above"}{" "}
      <BreakEvens row={row} />.
    </>
  );
}

function Sentence({ row }: { row: RobustnessRow }) {
  const { estimate, ci95_low: low, ci95_high: high } = row.elasticity;
  const interval = (
    <>
      <Num num={low} unit="elasticity" digits={2} label="Lower bound of the elasticity" /> to{" "}
      <Num num={high} unit="elasticity" digits={2} label="Upper bound of the elasticity" />
    </>
  );
  if (row.verdict === "unmeasured") {
    return (
      <>
        <Condition row={row} /> The interval ({interval}) includes 0, so the data do not show how
        volume reacts here. No amount is given: it would assume that customers barely notice the
        change.
      </>
    );
  }
  return (
    <>
      <Condition row={row} /> Estimated{" "}
      <Num num={estimate} unit="elasticity" digits={2} label="Estimated elasticity" />, interval{" "}
      {interval}
      {row.verdict === "undecided" && ": the data allow both a gain and a loss"}
      {row.margin_se && (
        <>
          . The break-even is{" "}
          <Num num={row.margin_se} digits={1} label="Distance in standard errors" /> standard errors
          from the estimate
        </>
      )}
      .
    </>
  );
}

const signedShare = (v: number) => percent(v, { signed: true });

export const ROBUSTNESS_ID = "robustness";

/** Moves keyboard focus to the panel, where the break-evens are. */
export function focusRobustness(): void {
  document.getElementById(ROBUSTNESS_ID)?.focus();
}

/** How wrong the estimate may be before the decision about the rate changes (ADR-0020). */
export function RobustnessPanel({
  data,
  exportScope,
}: {
  data: WhatIfResponse;
  exportScope: ReportScope;
}) {
  const { meta } = useApp();
  const rows = robustnessRows(data);
  const [first] = rows;
  if (!first) return null;
  const dimension = elasticityDimension(meta, data);
  const domain = scaleDomain(rows);
  const label = metricLabel(meta, first.output);
  const elasticity = (
    id: string,
    header: string,
    pick: (r: RobustnessRow) => Elasticity["estimate"],
  ): Column<RobustnessRow> => ({
    id,
    header,
    align: "right",
    sort: (r) => pick(r).value,
    format: "elasticity",
    render: (r) => <Num num={pick(r)} unit="elasticity" digits={2} />,
  });
  const columns: Column<RobustnessRow>[] = [
    {
      id: "group",
      header: dimensionLabel(meta, dimension),
      sort: (r) => valueLabel(meta, dimension, r.group),
      value: (r) => valueWithId(meta, dimension, r.group),
      render: (r) => valueLabel(meta, dimension, r.group),
    },
    {
      id: "change",
      header: "Rate change",
      align: "right",
      sort: (r) => r.price_change.value,
      format: "share",
      render: (r) => <Num num={r.price_change} text={signedShare(r.price_change.value)} />,
    },
    {
      id: "verdict",
      header: "Verdict",
      value: (r) => VERDICTS[r.verdict].label,
      render: (r) => VERDICTS[r.verdict].label,
    },
    {
      id: "break_even",
      header: "Break-even elasticity",
      align: "right",
      sort: (r) => r.break_even[0]?.value ?? null,
      value: (r) => r.break_even.map((b) => number(b.value, { digits: 3 })).join("; ") || "None",
      render: (r) => (r.break_even.length > 0 ? <BreakEvens row={r} /> : "None"),
    },
    elasticity("estimate", "Estimate", (r) => r.elasticity.estimate),
    elasticity("low", "95% CI, low", (r) => r.elasticity.ci95_low),
    elasticity("high", "95% CI, high", (r) => r.elasticity.ci95_high),
    {
      id: "distance",
      header: "Standard errors to break-even",
      align: "right",
      sort: (r) => r.margin_se?.value ?? null,
      render: (r) => <Num num={r.margin_se} digits={1} />,
    },
    {
      id: "effect",
      header: `Δ ${label} at the estimate`,
      align: "right",
      sort: (r) => r.effect?.value ?? null,
      format: "money",
      render: (r) => <Num num={r.effect} unit="money" compact signed />,
    },
  ];
  return (
    <div
      id={ROBUSTNESS_ID}
      role="group"
      aria-label="Break-even of each rate change"
      tabIndex={-1}
      className="scroll-mt-24 rounded-card outline-offset-2 focus:outline-2 focus:outline-accent"
    >
      <Panel
        title="Does the rate change hold up?"
        hint="For each changed rate: the elasticity at which it stops paying off, next to what the data say. The break-even does not depend on the estimate."
      >
        <ul className="divide-y divide-line">
          {rows.map((r) => {
            const name = valueLabel(meta, dimension, r.group);
            const verdict = VERDICTS[r.verdict];
            return (
              <li key={r.group} aria-label={name} className="py-3 first:pt-0">
                <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                  <h3 className="font-medium">
                    {name}{" "}
                    <Num
                      num={r.price_change}
                      text={signedShare(r.price_change.value)}
                      label="Rate change"
                    />
                  </h3>
                  <Badge tone={verdict.tone}>{verdict.label}</Badge>
                  <span className="ml-auto text-sm">
                    <span className="text-ink-muted">Δ {label} </span>
                    {r.effect ? (
                      <Num
                        num={r.effect}
                        unit="money"
                        compact
                        direction={metricDirection(meta, r.output)}
                        label={`Δ ${label} at the estimate`}
                      />
                    ) : (
                      <span className="text-ink-muted">{EMPTY}</span>
                    )}
                  </span>
                </div>
                <div className="mt-2">
                  <Scale row={r} domain={domain} />
                </div>
                <p className="mt-1.5 max-w-prose text-sm">
                  <Sentence row={r} />
                </p>
              </li>
            );
          })}
        </ul>
        <div
          aria-hidden
          className="mt-1 flex flex-wrap gap-x-5 gap-y-1 border-t border-line pt-2 text-xs text-ink-muted"
        >
          <span className="inline-flex items-center gap-1.5">
            <i className="h-3 w-4 rounded-xs bg-positive-tint" /> gain
          </span>
          <span className="inline-flex items-center gap-1.5">
            <i className="h-3 w-4 rounded-xs bg-negative-tint" /> loss
          </span>
          <span className="inline-flex items-center gap-1.5">
            <i className="h-3.5 w-0.5 bg-ink" /> break-even
          </span>
          <span className="inline-flex items-center gap-1.5">
            <i className="h-1 w-4 rounded-full bg-accent" /> estimate with its 95% interval
          </span>
          <span className="inline-flex items-center gap-1.5">
            <i className="h-3.5 w-px bg-ink-muted/50" /> 0, no reaction
          </span>
        </div>
        <p className="mt-2 max-w-prose text-xs text-ink-muted">
          The interval covers chance in the data, not a systematic error. If rates were raised when
          demand was strong, the estimate is too close to 0 and the interval does not show it.
          {rows.some((r) => r.verdict === "unmeasured") &&
            " The totals above still include the values whose reaction is not measured."}
        </p>
        <ChartTable
          columns={columns}
          rows={rows}
          rowKey={(r) => r.group}
          caption="Break-even elasticity of each rate change"
          exportName="decision robustness"
          exportScope={exportScope}
        />
      </Panel>
    </div>
  );
}
