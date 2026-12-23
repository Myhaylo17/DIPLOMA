import { Info } from "lucide-react";
import { useMemo } from "react";
import { useQualityQuery } from "@/api/queries";
import type { Num as NumValue, QualitySummary } from "@/api/types";
import { Badge, type Tone } from "@/components/Badge";
import { Chart } from "@/components/chart/Chart";
import { type Column, DataTable } from "@/components/DataTable";
import { Num } from "@/components/Num";
import { Panel } from "@/components/Panel";
import { EmptyState, QueryState } from "@/components/QueryState";
import { Select } from "@/components/Select";
import { EMPTY, percent } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useApp } from "@/state/appContext";
import { QuarantineInspector } from "./QuarantineInspector";
import { sankeyOption } from "./sankey";

type Rule = QualitySummary["rules"][number];

const SEVERITY: Record<string, { tone: Tone; meaning: string }> = {
  error: { tone: "quarantine", meaning: "Row goes to quarantine" },
  warning: { tone: "warning", meaning: "Row is kept and flagged" },
  alert: { tone: "neutral", meaning: "Business alert, no row is touched" },
};

function Figure({
  label,
  num,
  rule,
  note,
}: {
  label: string;
  num: NumValue;
  rule?: boolean;
  note?: string;
}) {
  return (
    <div>
      <p className="font-sans text-xs text-ink-muted">{label}</p>
      <Num
        num={num}
        unit="count"
        label={label}
        className={cn("text-lg font-semibold", rule && "reconciled")}
      />
      {note && <p className="mt-1 font-sans text-xs text-ink-muted">{note}</p>}
    </div>
  );
}

/** Health against the SLA, and the proof that no row was lost: in = passed + quarantined. */
function HealthLine({ data }: { data: QualitySummary }) {
  const { health, selected: s } = data;
  const [score, sla] = [health.score?.value ?? null, health.sla.value];
  const balanced = s.rows_ok.value + s.rows_quarantined.value === s.rows_in.value;
  // The scale starts at 90%: every realistic score and the target fit into the last tenth.
  const at = (v: number) => `${Math.max(0, Math.min(1, (v - 0.9) / 0.1)) * 100}%`;
  return (
    <div className="grid gap-4 lg:grid-cols-[22rem_minmax(0,1fr)]">
      <section
        aria-label="Data Health"
        className="panel rounded-card border border-line bg-surface p-4"
      >
        <h2 className="text-sm text-ink-muted">Data Health</h2>
        <div className="mt-1 flex items-baseline gap-3">
          <Num
            num={health.score}
            text={score === null ? EMPTY : percent(score, { digits: 2 })}
            label="Data Health"
            className="font-display text-2xl font-semibold"
          />
          <Badge tone={health.meets_sla ? "positive" : "warning"}>
            {health.meets_sla ? "▲ meets" : "▼ below"} {percent(sla, { digits: 0 })} SLA
          </Badge>
        </div>
        <div aria-hidden className="relative mt-4 h-2 rounded-xs bg-line">
          <div
            className={cn(
              "absolute inset-y-0 left-0 rounded-xs",
              health.meets_sla ? "bg-positive" : "bg-warning",
            )}
            style={{ width: at(score ?? 0) }}
          />
          <div className="absolute -inset-y-1 w-0.5 bg-ink" style={{ left: at(sla) }} />
        </div>
        <div aria-hidden className="relative mt-1.5 h-4 text-xs text-ink-muted">
          <span className="absolute left-0">90%</span>
          <span className="absolute -translate-x-1/2" style={{ left: at(sla) }}>
            SLA
          </span>
          <span className="absolute right-0">100%</span>
        </div>
      </section>
      <section
        aria-label="Row balance"
        className="panel flex flex-wrap items-start gap-x-8 gap-y-3 rounded-card border border-line bg-surface p-4 font-display"
      >
        <Figure label="Passed" num={s.rows_ok} />
        <span aria-hidden className="pt-4 text-lg text-ink-muted">
          +
        </span>
        <Figure label="Quarantined" num={s.rows_quarantined} />
        <span aria-hidden className="pt-4 text-lg text-ink-muted">
          =
        </span>
        <Figure
          label="Rows in"
          num={s.rows_in}
          rule={balanced}
          note={balanced ? "no row was lost" : "the counts do not add up"}
        />
        <div className="ml-auto border-l border-line pl-6">
          <Figure
            label="Passed with a warning"
            num={s.rows_warned}
            note="part of the passed rows"
          />
        </div>
      </section>
    </div>
  );
}

function RulesPanel({ data }: { data: QualitySummary }) {
  const { url } = useApp();
  const columns: Column<Rule>[] = [
    {
      id: "code",
      header: "Rule",
      sort: (r) => r.code,
      render: (r) => (
        <span className="whitespace-nowrap">
          <span className="font-medium">{r.code}</span>{" "}
          <span className="font-mono text-xs">{r.name}</span>
        </span>
      ),
    },
    {
      id: "description",
      header: "Checks",
      csv: (r) => r.description,
      render: (r) => r.description,
    },
    {
      id: "severity",
      header: "Outcome",
      sort: (r) => r.severity,
      render: (r) => (
        <Badge
          tone={SEVERITY[r.severity]?.tone ?? "neutral"}
          {...(SEVERITY[r.severity] ? { title: SEVERITY[r.severity]?.meaning ?? "" } : {})}
        >
          {r.severity}
        </Badge>
      ),
    },
    {
      id: "rows",
      header: "Found",
      align: "right",
      sort: (r) => r.rows.value,
      render: (r) => <Num num={r.rows} unit="count" />,
    },
    {
      id: "inspect",
      header: "Rows",
      render: (r) =>
        r.severity === "error" && r.rows.value > 0 ? (
          <button
            type="button"
            aria-label={`Inspect ${r.code}`}
            className="rounded-xs text-accent hover:underline"
            onClick={() => {
              url.patch({ rule_code: r.code });
              document.getElementById("quarantine")?.scrollIntoView({ block: "start" });
            }}
          >
            Inspect
          </button>
        ) : null,
    },
  ];
  return (
    <Panel
      title="Rules"
      hint="An error sends the row to quarantine, a warning keeps it, an alert only informs."
    >
      <DataTable
        columns={columns}
        rows={data.rules}
        rowKey={(r) => r.code}
        caption="Data quality rules"
        csvName="dq_rules"
      />
    </Panel>
  );
}

function Results({ data, batchId }: { data: QualitySummary; batchId: string | undefined }) {
  const option = useMemo(() => sankeyOption(data), [data]);
  return (
    <div className="space-y-4">
      <HealthLine data={data} />
      <Panel
        title="Path of the rows"
        hint="Bronze → DQ Gate → Silver / Gold, or a reason for quarantine. Widths are true to scale."
      >
        <Chart
          option={option}
          height={340}
          label={`Row flow: ${data.sankey.links
            .map((l) => `${l.source} to ${l.target} ${l.rows.value}`)
            .join("; ")}`}
        />
      </Panel>
      <RulesPanel data={data} />
      <p className="flex gap-2 rounded border border-line bg-surface px-4 py-3 text-sm">
        <Info aria-hidden className="mt-0.5 size-4 shrink-0 text-ink-muted" />
        <span>
          <Num num={data.alerts.negative_margin_cells} unit="count" label="Cells below zero" /> of{" "}
          <Num num={data.alerts.total_cells} unit="count" label="All cells" /> segment-months are
          below zero. {data.alerts.note}
        </span>
      </p>
      <div id="quarantine" className="scroll-mt-16">
        <QuarantineInspector rules={data.rules} batchId={batchId} />
      </div>
    </div>
  );
}

const ALL = "";

export function QualityPage() {
  const { url } = useApp();
  const batchId = url.get("batch_id");
  const query = useQualityQuery(url.profile, batchId);
  const batches = query.data?.batches ?? [];
  return (
    <div className="space-y-4">
      <Select
        label="Batch"
        value={batchId ?? ALL}
        options={[
          { value: ALL, label: `All batches${batches.length > 0 ? ` (${batches.length})` : ""}` },
          ...batches.map((b) => ({ value: b.batch_id, label: b.batch_id })),
          // Keeps the value of a link visible even when the batch is unknown.
          ...(batchId && !batches.some((b) => b.batch_id === batchId)
            ? [{ value: batchId, label: batchId }]
            : []),
        ]}
        onChange={(id) => {
          url.patch({ batch_id: id });
        }}
      />
      <QueryState
        query={query}
        height={640}
        empty={(d) =>
          d.selected.rows_in.value === 0 && (
            <EmptyState title="No rows in this batch">Choose another batch.</EmptyState>
          )
        }
      >
        {(d) => <Results data={d} batchId={batchId} />}
      </QueryState>
    </div>
  );
}
