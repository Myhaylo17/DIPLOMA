import { ChevronLeft, ChevronRight } from "lucide-react";
import { useState } from "react";
import { useQuarantineQuery } from "@/api/queries";
import type { QualitySummary, QuarantineItem } from "@/api/types";
import { Badge } from "@/components/Badge";
import { type Column, DataTable } from "@/components/DataTable";
import { Panel } from "@/components/Panel";
import { EmptyState, QueryState } from "@/components/QueryState";
import { Select } from "@/components/Select";
import { Button } from "@/components/ui/button";
import { number, timestamp } from "@/lib/format";
import { useApp } from "@/state/appContext";

export const PAGE_SIZE = 25;
const ALL = "";

const keyOf = (r: QuarantineItem) =>
  [r.batch_id, r.source_table, r.extract_seq, r.rule_code].join(":");

interface QuarantineInspectorProps {
  rules: QualitySummary["rules"];
  batchId: string | undefined;
}

/** Rows that were set aside, with the reason and the raw record as it arrived. */
export function QuarantineInspector({ rules, batchId }: QuarantineInspectorProps) {
  const { url } = useApp();
  const rule = url.get("rule_code") ?? ALL;
  const [page, setPage] = useState({ scope: "", index: 0 });
  const [picked, setPicked] = useState<string | null>(null);
  // Another rule or batch is another list: start from its first page.
  const scope = `${batchId ?? ""}|${rule}`;
  const index = page.scope === scope ? page.index : 0;

  const query = useQuarantineQuery({
    limit: PAGE_SIZE,
    offset: index * PAGE_SIZE,
    ...(url.profile ? { profile: url.profile } : {}),
    ...(batchId ? { batch_id: batchId } : {}),
    ...(rule ? { rule_code: rule } : {}),
  });

  const titleOf = (code: string) => rules.find((r) => r.code === code)?.title ?? code;

  // Counts and ids of single records are facts of the row, not metrics: they have no explain key.
  const columns: Column<QuarantineItem>[] = [
    {
      id: "rule",
      header: "Rule",
      value: (r) => `${r.rule_code} ${r.rule_name}`,
      render: (r) => <Badge tone="quarantine">{r.rule_code}</Badge>,
    },
    { id: "reason", header: "Reason", value: (r) => r.reason, render: (r) => r.reason },
    {
      id: "source",
      header: "Record",
      value: (r) => `${r.source_table} ${r.booking_id}`,
      render: (r) => (
        <span className="font-mono text-xs whitespace-nowrap">
          {r.source_table} {r.booking_id}
        </span>
      ),
    },
    {
      id: "raw",
      header: "Raw record",
      value: (r) => JSON.stringify(r.raw_payload),
      render: (r) => (
        <button
          type="button"
          aria-pressed={keyOf(r) === picked}
          aria-label={`Show JSON of record ${r.booking_id}`}
          className="rounded-xs whitespace-nowrap text-accent hover:underline aria-pressed:font-semibold"
          onClick={() => {
            setPicked(keyOf(r));
          }}
        >
          Show JSON
        </button>
      ),
    },
  ];

  return (
    <Panel
      title="Quarantine inspector"
      hint="Rows set aside are never deleted: each keeps its reason and its original record."
      actions={
        <Select
          label="Rule"
          value={rule}
          options={[
            { value: ALL, label: "All rules" },
            ...rules
              .filter((r) => r.severity === "error")
              .map((r) => ({ value: r.code, label: `${r.code} ${r.title}` })),
          ]}
          onChange={(code) => {
            url.patch({ rule_code: code });
          }}
        />
      }
    >
      <QueryState
        query={query}
        height={320}
        empty={(d) =>
          d.total === 0 && (
            <EmptyState title="Nothing in quarantine">
              No rows were set aside for this batch and rule.
            </EmptyState>
          )
        }
      >
        {(d) => {
          const selected = d.items.find((r) => keyOf(r) === picked) ?? d.items[0];
          const last = Math.max(0, Math.ceil(d.total / PAGE_SIZE) - 1);
          const go = (to: number) => {
            setPage({ scope, index: to });
          };
          return (
            <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_24rem]">
              <DataTable
                columns={columns}
                rows={d.items}
                rowKey={keyOf}
                caption="Quarantined rows"
                exportName="quarantined rows"
                exportScope={{
                  facts: [
                    ["Batch", batchId ?? "All batches"],
                    ["Rule", rule || "All rules"],
                    [
                      "Rows",
                      `${number(d.offset + 1)}–${number(d.offset + d.items.length)} of ${number(d.total)}`,
                    ],
                  ],
                }}
                toolbar={
                  <nav aria-label="Pages of the quarantine" className="flex items-center gap-2">
                    <Button
                      size="icon"
                      aria-label="Previous page"
                      disabled={index === 0}
                      onClick={() => {
                        go(index - 1);
                      }}
                    >
                      <ChevronLeft aria-hidden className="size-4" />
                    </Button>
                    <span role="status" className="text-sm">
                      {number(d.offset + 1)}–{number(d.offset + d.items.length)} of{" "}
                      {number(d.total)}
                    </span>
                    <Button
                      size="icon"
                      aria-label="Next page"
                      disabled={index >= last}
                      onClick={() => {
                        go(index + 1);
                      }}
                    >
                      <ChevronRight aria-hidden className="size-4" />
                    </Button>
                    <span className="text-xs text-ink-muted">The report covers this page</span>
                  </nav>
                }
              />
              {selected && (
                <section aria-label="Raw record" className="min-w-0">
                  <h3 className="text-sm font-medium">
                    {selected.source_table} {selected.booking_id}
                  </h3>
                  <p className="mt-0.5 text-xs text-ink-muted">
                    {selected.rule_code} {titleOf(selected.rule_code)}: {selected.reason}. Batch{" "}
                    {selected.batch_id}, detected {timestamp(selected.detected_at)}.
                  </p>
                  <pre
                    tabIndex={0}
                    className="print-expand mt-2 max-h-[420px] overflow-auto rounded border border-line bg-sunken p-3 font-mono text-xs"
                  >
                    {JSON.stringify(selected.raw_payload, null, 2)}
                  </pre>
                </section>
              )}
            </div>
          );
        }}
      </QueryState>
    </Panel>
  );
}
