import { useId } from "react";
import type { BlastMetric, BlastNode, BlastResponse, BlastRule } from "@/api/types";
import { Badge } from "@/components/Badge";
import { ChartTable } from "@/components/ChartTable";
import type { Column } from "@/components/DataTable";
import { Notices } from "@/components/Notices";
import { Panel } from "@/components/Panel";
import { EmptyState } from "@/components/QueryState";
import { Button } from "@/components/ui/button";
import { Num } from "@/components/Num";
import { cn } from "@/lib/utils";
import { EFFECT_WORDS, type Phantom, STATUS_WORDS } from "./blast";
import { layerTitle } from "./Graph";

const SELF_EXPLAINING = new Set(["score_looks_better"]);

interface RulesProps {
  rules: BlastRule[];
  /** Label of the measure that a leaked row would add to; `null` when the profile has none. */
  measure: string | null;
  picked: readonly string[];
  /** Codes of the link that the profile does not know. */
  unknown: readonly string[];
  onToggle: (code: string, on: boolean) => void;
  onClear: () => void;
  /** Leaves the unknown codes out and keeps the rest. */
  onDropUnknown: () => void;
}

/** The second line of a rule: its rows and what they would add, or why they would add nothing. */
function Figures({ rule, measure }: { rule: BlastRule; measure: string | null }) {
  if (rule.rows.value === 0) return <>No rows held back</>;
  const kpi = measure ?? "the KPI";
  let tail: React.ReactNode;
  if (measure === null) tail = " · rows only, no amount in this profile";
  else if (rule.phantom === null) tail = " · no usable amount";
  else if (rule.phantom.value === 0) {
    // Rows can also count and be worth 0; then the amount is 0 and the reason is not the status.
    tail =
      (rule.rows_counted?.value ?? 0) > 0
        ? " · phantom 0: the amounts written are 0"
        : ` · phantom 0: its records do not count in ${kpi}`;
  } else {
    tail = (
      <>
        {" "}
        · phantom <Num num={rule.phantom} unit="money" compact />
      </>
    );
  }
  return (
    <>
      <Num num={rule.rows} unit="count" /> {rule.rows.value === 1 ? "row" : "rows"} held back
      {tail}
    </>
  );
}

function RuleRow({
  rule,
  measure,
  on,
  onToggle,
}: {
  rule: BlastRule;
  measure: string | null;
  on: boolean;
  onToggle: (on: boolean) => void;
}) {
  const id = useId();
  return (
    <li
      className={cn(
        "-mt-px flex items-start gap-2.5 border-t border-line px-4 py-2.5",
        on && "bg-warning-tint",
      )}
    >
      <input
        id={id}
        type="checkbox"
        className="mt-0.5 size-4 shrink-0 accent-accent"
        checked={on}
        aria-describedby={`${id}-figures`}
        onChange={(e) => {
          onToggle(e.target.checked);
        }}
      />
      <div className="min-w-0 flex-1">
        <label htmlFor={id} className="block cursor-pointer text-sm leading-snug">
          <span className="font-mono text-xs font-semibold">{rule.code}</span> {rule.title}
        </label>
        <p id={`${id}-figures`} className="mt-0.5 text-xs text-ink-muted tabular-nums">
          <Figures rule={rule} measure={measure} />
        </p>
      </div>
    </li>
  );
}

/** The catalogue of error rules, each with a switch; the selection is kept by the page. */
export function RulesPanel({
  rules,
  measure,
  picked,
  unknown,
  onToggle,
  onClear,
  onDropUnknown,
}: RulesProps) {
  return (
    <Panel
      title="Simulate DQ Rule Failure"
      hint="Switch a rule off to see which rows would pass the gate and what they would reach."
      bodyClassName="@container overflow-hidden rounded-b-card p-0"
      actions={
        <Button disabled={picked.length === 0 && unknown.length === 0} onClick={onClear}>
          Clear
        </Button>
      }
    >
      {unknown.length > 0 && (
        <div
          role="alert"
          className="m-4 space-y-2 rounded border border-negative/30 bg-negative-tint p-3"
        >
          <p className="text-sm font-medium">
            This link names {unknown.length === 1 ? "a rule" : "rules"} that the profile does not
            have: <span className="font-mono">{unknown.join(", ")}</span>.
          </p>
          <p className="text-xs text-ink-muted">
            {unknown.length === 1 ? "It is" : "They are"} ignored. Known rules:{" "}
            {rules.map((r) => r.code).join(", ") || "none"}.
          </p>
          <div className="flex flex-wrap gap-2">
            {picked.length > 0 && <Button onClick={onDropUnknown}>Keep the known rules</Button>}
            <Button onClick={onClear}>Clear the selection</Button>
          </div>
        </div>
      )}
      {rules.length === 0 ? (
        <EmptyState title="This profile has no error rules." />
      ) : (
        // One column beside the graph, two where the panel has the width of the page.
        <ul className="grid @3xl:grid-cols-2">
          {rules.map((rule) => (
            <RuleRow
              key={rule.code}
              rule={rule}
              measure={measure}
              on={picked.includes(rule.code)}
              onToggle={(on) => {
                onToggle(rule.code, on);
              }}
            />
          ))}
        </ul>
      )}
    </Panel>
  );
}

function Line({ term, children }: { term: string; children: React.ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-1.5">
      <dt className="text-sm text-ink-muted">{term}</dt>
      <dd className="text-right text-sm font-medium tabular-nums">{children}</dd>
    </div>
  );
}

const WHY: Record<Exclude<Phantom, "amount">, string> = {
  zero: "These records do not count in {measure}, for example because their status excludes them, so no amount reaches it. They still pass the gate and are stored in the tables shown.",
  none: "The rows that count have no usable amount, so the amount cannot be given.",
  unmeasured: "This profile gives no amount to a leaked row: only the rows are counted.",
};

interface SummaryProps {
  response: BlastResponse;
  phantom: Phantom;
  updating: boolean;
}

/** What the selected rules would let through; the amount is phantom, never lost revenue. */
export function Summary({ response, phantom, updating }: SummaryProps) {
  const { blast, measure_label: measure } = response;
  if (!blast) return null;
  const { totals, health } = blast;
  const warn = response.notices.find((n) => SELF_EXPLAINING.has(n.code));
  const shown = response.notices.filter((n) => !SELF_EXPLAINING.has(n.code));
  const kpi = measure ?? "the KPI";
  return (
    <Panel
      title="What would pass"
      hint={measure ? `Phantom values on ${measure}, not a loss.` : "Rows only."}
      className={cn(updating && "opacity-80")}
      bodyClassName="space-y-3"
    >
      <dl data-testid="blast-summary" className="divide-y divide-line">
        <Line term="Rows that would pass the gate">
          <Num num={totals.rows} unit="count" />
        </Line>
        {measure && (
          <>
            <Line term={`Of them count in ${kpi}`}>
              <Num num={totals.rows_counted} unit="count" />
            </Line>
            {totals.rows_unvalued && totals.rows_unvalued.value > 0 && (
              <Line term="Without a usable amount">
                <Num num={totals.rows_unvalued} unit="count" />
              </Line>
            )}
            {totals.carried && (
              <Line term="Amount written in all these rows">
                <Num num={totals.carried} unit="money" compact />
              </Line>
            )}
            <Line term={`Phantom amount on ${kpi}`}>
              {totals.phantom === null ? (
                "no usable amount"
              ) : (
                <Num num={totals.phantom} unit="money" direction="neutral" signed compact />
              )}
            </Line>
          </>
        )}
        <Line term="Health Score now">
          <Num num={health.now} unit="share" />
        </Line>
        <Line term="With the rules off">
          <Num num={health.open} unit="share" />{" "}
          <span className="text-xs text-ink-muted">
            (<Num num={health.change} unit="points" direction="neutral" />)
          </span>
        </Line>
        <Line term="Target">
          <Num num={health.sla} unit="share" />
        </Line>
      </dl>
      <p className="flex gap-1.5 rounded bg-warning-tint px-3 py-2 text-xs text-warning">
        {warn?.message ??
          "A better score here means worse data: fewer rows are rejected, not fewer defects."}
      </p>
      {phantom !== "amount" && (
        <p data-testid="blast-why" className="text-sm">
          {WHY[phantom].replace("{measure}", kpi)}
        </p>
      )}
      <Notices notices={shown} />
    </Panel>
  );
}

/** Tables with the numbers of the graph: the way to them without a mouse and for screen readers. */
export function BlastTables({
  blast,
  className = "",
}: {
  blast: NonNullable<BlastResponse["blast"]>;
  className?: string;
}) {
  const metrics: Column<BlastMetric>[] = [
    { id: "metric", header: "Metric", sort: (m) => m.label, render: (m) => m.label },
    {
      id: "effect",
      header: "Effect",
      title: "How the amount reaches the metric",
      sort: (m) => m.effect,
      render: (m) => (
        <Badge tone={m.effect === "unaffected" ? "neutral" : "warning"}>
          {EFFECT_WORDS[m.effect]}
        </Badge>
      ),
    },
    {
      id: "base",
      header: "Value over the complete months",
      align: "right",
      sort: (m) => m.base.value,
      render: (m) => <Num num={m.base} unit={m.unit} />,
    },
    {
      id: "value",
      header: "Phantom amount",
      align: "right",
      sort: (m) => m.value?.value ?? null,
      render: (m) => <Num num={m.value} unit={m.unit} direction="neutral" signed />,
    },
    {
      id: "share",
      header: "Share of the value",
      align: "right",
      sort: (m) => m.share?.value ?? null,
      render: (m) => <Num num={m.share} unit="share" />,
    },
    { id: "reason", header: "Why", render: (m) => m.reason },
  ];
  const nodes: Column<BlastNode>[] = [
    {
      id: "node",
      header: "Node",
      sort: (n) => n.label,
      render: (n) => <span className="font-mono text-xs">{n.label}</span>,
    },
    {
      id: "layer",
      header: "Layer",
      sort: (n) => layerTitle(n.layer),
      render: (n) => layerTitle(n.layer),
    },
    {
      id: "status",
      header: "Status",
      sort: (n) => n.status,
      render: (n) => STATUS_WORDS[n.status],
    },
    {
      id: "rows",
      header: "Rows",
      align: "right",
      sort: (n) => n.rows?.value ?? null,
      render: (n) => <Num num={n.rows} unit="count" direction="neutral" signed />,
    },
    {
      id: "value",
      header: "Amount",
      align: "right",
      sort: (n) => n.value?.value ?? null,
      render: (n) => <Num num={n.value} unit="money" direction="neutral" signed />,
    },
    { id: "reason", header: "Why", render: (n) => n.reason },
  ];
  return (
    <Panel
      className={className}
      title="Numbers behind the graph"
      hint="The same figures as the badges, as tables."
    >
      <div className="space-y-2">
        <ChartTable
          columns={metrics}
          rows={blast.metrics}
          rowKey={(m) => m.id}
          caption="Effect of the selected rules on the metrics"
          exportName="blast metrics"
        />
        <ChartTable
          columns={nodes}
          rows={blast.nodes.filter((n) => n.status !== "unaffected")}
          rowKey={(n) => n.id}
          caption="Nodes reached by the selected rules"
          exportName="blast nodes"
        />
      </div>
    </Panel>
  );
}
