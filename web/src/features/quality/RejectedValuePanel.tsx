import { useMemo } from "react";
import type { Materiality, MaterialityCounts, QualitySummary } from "@/api/types";
import { type Column, DataTable } from "@/components/DataTable";
import { Num } from "@/components/Num";
import { Panel } from "@/components/Panel";
import { EMPTY, percent } from "@/lib/format";
import { InspectRuleButton } from "./InspectRuleButton";
import { type Rule, RuleName } from "./RuleHint";

type RuleValue = Materiality["rules"][number];

const NOTHING = "Nothing was rejected in this selection.";

/** Why a group of rows has no value, from the rows that could not be valued. */
function reasonOf(counts: MaterialityCounts): string {
  const [other, none] = [counts.rows_other_currency.value, counts.rows_no_amount.value];
  if (other > 0 && none === 0) return "other currency only";
  if (none > 0 && other === 0) return "no usable amount";
  return "no row could be valued";
}

function Figure({
  label,
  num,
  unit,
  note,
  large,
}: {
  label: string;
  num: MaterialityCounts["value"];
  unit: "money" | "count";
  note?: string | undefined;
  large?: boolean;
}) {
  return (
    <div>
      <p className="font-sans text-xs text-ink-muted">{label}</p>
      <Num
        num={num}
        unit={unit}
        compact={unit === "money"}
        label={label}
        className={large ? "font-display text-2xl font-semibold" : "text-lg font-semibold"}
      />
      {note && <p className="mt-1 font-sans text-xs text-ink-muted">{note}</p>}
    </div>
  );
}

function Share({ value, total }: { value: number | null; total: number | null }) {
  if (value === null || total === null || total <= 0)
    return <span className="text-ink-muted">{EMPTY}</span>;
  const share = value / total;
  return (
    <span className="inline-flex items-center justify-end gap-2">
      <span>{percent(share)}</span>
      <span aria-hidden className="h-1.5 w-16 rounded-xs bg-line">
        <span
          className="block h-full rounded-xs bg-accent"
          style={{ width: `${Math.min(1, share) * 100}%` }}
        />
      </span>
    </span>
  );
}

function ruleColumns(rules: Map<string, Rule>, total: number | null): Column<RuleValue>[] {
  return [
    {
      id: "rule",
      header: "Rule",
      sort: (r) => r.rule_code,
      value: (r) => {
        const rule = rules.get(r.rule_code);
        return rule ? `${rule.code} ${rule.name}` : r.rule_code;
      },
      render: (r) => {
        const rule = rules.get(r.rule_code);
        return rule ? <RuleName rule={rule} /> : <span className="font-medium">{r.rule_code}</span>;
      },
    },
    {
      id: "value",
      header: "Value",
      align: "right",
      format: "money",
      sort: (r) => r.value?.value ?? null,
      render: (r) =>
        r.value ? (
          <Num num={r.value} unit="money" label={`${r.rule_code} value`} />
        ) : (
          <span className="inline-flex flex-wrap items-baseline justify-end gap-x-2">
            <span className="text-ink-muted">{EMPTY}</span>
            <span className="text-xs text-ink-muted">{reasonOf(r)}</span>
          </span>
        ),
    },
    {
      id: "share",
      header: "Share of the value",
      align: "right",
      format: "share",
      sort: (r) => (r.value && total ? r.value.value / total : null),
      render: (r) => <Share value={r.value?.value ?? null} total={total} />,
    },
    {
      id: "valued",
      header: "Rows valued",
      align: "right",
      format: "count",
      sort: (r) => r.rows_valued.value,
      render: (r) => <Num num={r.rows_valued} unit="count" label={`${r.rule_code} rows valued`} />,
    },
    {
      id: "other_currency",
      header: "Other currency",
      align: "right",
      format: "count",
      sort: (r) => r.rows_other_currency.value,
      render: (r) => (
        <Num num={r.rows_other_currency} unit="count" label={`${r.rule_code} other currency`} />
      ),
    },
    {
      id: "no_amount",
      header: "No usable amount",
      align: "right",
      format: "count",
      sort: (r) => r.rows_no_amount.value,
      render: (r) => (
        <Num num={r.rows_no_amount} unit="count" label={`${r.rule_code} no usable amount`} />
      ),
    },
    {
      id: "inspect",
      header: "Rows",
      render: (r) => <InspectRuleButton code={r.rule_code} />,
    },
  ];
}

/** What the rejected rows carry in money, with the rows that could not be valued kept apart. */
export function RejectedValuePanel({ data }: { data: QualitySummary }) {
  const { materiality } = data;
  const rules = useMemo(() => new Map(data.rules.map((r) => [r.code, r])), [data.rules]);
  if (!materiality) return null;
  const { total } = materiality;
  const nothing = materiality.rules.length === 0;
  return (
    <Panel
      title="Value carried by rejected rows"
      hint="Amounts as the rejected rows carry them, in the currency of the profile."
    >
      {nothing ? (
        <p className="py-4 text-center text-ink-muted">{NOTHING}</p>
      ) : (
        <div className="space-y-4">
          <div className="flex flex-wrap items-start gap-x-8 gap-y-3 font-display">
            <Figure
              label="Value in rejected rows"
              num={total.value}
              unit="money"
              large
              note={total.value ? undefined : reasonOf(total)}
            />
            <Figure label="Rows behind it" num={total.rows_valued} unit="count" />
            <div className="border-l border-line pl-6">
              <p className="font-sans text-xs text-ink-muted">Left out of the sum</p>
              <div className="mt-1 flex flex-wrap gap-x-8 gap-y-3">
                <Figure label="Other currency" num={total.rows_other_currency} unit="count" />
                <Figure label="No usable amount" num={total.rows_no_amount} unit="count" />
              </div>
            </div>
          </div>
          <p className="max-w-prose text-sm text-ink-muted">{materiality.note}</p>
          <DataTable
            columns={ruleColumns(rules, total.value?.value ?? null)}
            rows={materiality.rules}
            rowKey={(r) => r.rule_code}
            caption="Value carried by rejected rows, by rule"
            exportName="dq rejected value"
            exportScope={{
              facts: [
                ["Batch", data.batch_id ?? "All batches"],
                ["Note", materiality.note],
              ],
            }}
            initialSort={{ id: "value", desc: true }}
          />
        </div>
      )}
    </Panel>
  );
}
