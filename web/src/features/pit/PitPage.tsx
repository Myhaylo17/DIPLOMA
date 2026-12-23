import { Search } from "lucide-react";
import { useMemo, useState } from "react";
import { usePitQuery } from "@/api/queries";
import type { PitDiscrepancy, PitQuery, PitResponse } from "@/api/types";
import { Badge } from "@/components/Badge";
import { Chart } from "@/components/chart/Chart";
import { ChartTable } from "@/components/ChartTable";
import { type Column, DataTable } from "@/components/DataTable";
import { Notices } from "@/components/Notices";
import { Num } from "@/components/Num";
import { Panel } from "@/components/Panel";
import { EmptyState, QueryState } from "@/components/QueryState";
import { Segmented } from "@/components/Segmented";
import { Select } from "@/components/Select";
import { byUnit, EMPTY, month, number, percent, period } from "@/lib/format";
import type { ReportScope } from "@/shell/useReport";
import {
  dimensionLabel,
  segmentLabel,
  useApp,
  valueId,
  valueLabel,
  valueWithId,
} from "@/state/appContext";
import { distortionOption, timelineOption, validity, versionsOf } from "./charts";

/** The most rows the API returns (A-036). */
const TOP = 100;

type Key = Record<string, string>;
type Breakdown = PitResponse["by_key"][number];
type Monthly = PitResponse["monthly"][number];

const scopeOf = (data: PitResponse): ReportScope => ({
  facts: [
    ["Audit", data.label],
    ["Audited period", period(data.period.start, data.period.end)],
  ],
});

const MONTHLY: Column<Monthly>[] = [
  {
    id: "month",
    header: "Month",
    sort: (r) => r.month,
    format: "month",
    render: (r) => month(r.month),
  },
  {
    id: "pit",
    header: "PIT (Truth)",
    align: "right",
    sort: (r) => r.pit.value,
    format: "money",
    render: (r) => <Num num={r.pit} unit="money" compact />,
  },
  {
    id: "naive",
    header: "Naive",
    align: "right",
    sort: (r) => r.naive.value,
    format: "money",
    render: (r) => <Num num={r.naive} unit="money" compact />,
  },
  {
    id: "difference",
    header: "Distortion",
    align: "right",
    sort: (r) => r.difference.value,
    format: "money",
    render: (r) => <Num num={r.difference} unit="money" compact direction="neutral" />,
  },
];

function Verdict({ data }: { data: PitResponse }) {
  const { totals, period: p } = data;
  const diff = totals.difference.value;
  const verb = diff > 0 ? "overstates" : diff < 0 ? "understates" : "does not change";
  return (
    <section aria-label="Verdict" className="border-l-4 border-accent pl-4">
      <h2 className="font-display text-lg font-semibold">
        Valuing the past at today&apos;s rate {verb} {period(p.start, p.end)}
        {diff !== 0 && (
          <>
            {" by "}
            <Num
              num={{ ...totals.difference, value: Math.abs(diff) }}
              unit="money"
              compact
              label="Distortion"
            />
            {totals.relative && (
              <>
                {" ("}
                <Num
                  num={totals.relative}
                  text={percent(totals.relative.value, { signed: true })}
                  label="Relative distortion"
                />
                )
              </>
            )}
          </>
        )}
        .
      </h2>
      <div className="mt-3 flex flex-wrap items-start gap-x-10 gap-y-3 font-display">
        <div>
          <p className="font-sans text-xs text-ink-muted">SCD2 PIT (Truth)</p>
          <Num
            num={totals.pit}
            unit="money"
            className="reconciled text-lg font-semibold"
            label="SCD2 PIT (Truth)"
          />
          <p className="mt-1 font-sans text-xs text-ink-muted">version valid on the booking date</p>
        </div>
        <div>
          <p className="font-sans text-xs text-ink-muted">Naive</p>
          <Num num={totals.naive} unit="money" className="text-lg font-semibold" label="Naive" />
          <p className="mt-1 font-sans text-xs text-ink-muted">current version for every date</p>
        </div>
        <div>
          <p className="font-sans text-xs text-ink-muted">Distortion</p>
          <Num
            num={totals.difference}
            unit="money"
            direction="neutral"
            className="text-lg font-semibold"
            label="Distortion"
          />
          <p className="mt-1 font-sans text-xs text-ink-muted">
            over <Num num={totals.quantity} unit="days" label="Valued quantity" />
          </p>
        </div>
        {totals.unmatched_quantity.value > 0 && (
          <Badge tone="warning">
            <Num num={totals.unmatched_quantity} unit="days" label="Quantity without a version" />
            &nbsp;without a version are left out
          </Badge>
        )}
      </div>
    </section>
  );
}

function BreakdownPanel({ data }: { data: PitResponse }) {
  const { meta } = useApp();
  const [picked, setPicked] = useState(data.by_key[0]?.key ?? "");
  const breakdown = data.by_key.find((b) => b.key === picked) ?? data.by_key[0];
  if (!breakdown) return null;
  const columns: Column<Breakdown["rows"][number]>[] = [
    {
      id: "value",
      header: breakdown.label,
      sort: (r) => valueLabel(meta, breakdown.key, r.value),
      value: (r) => valueWithId(meta, breakdown.key, r.value),
      render: (r) => valueLabel(meta, breakdown.key, r.value),
    },
    {
      id: "pit",
      header: "PIT (Truth)",
      align: "right",
      sort: (r) => r.pit.value,
      format: "money",
      render: (r) => <Num num={r.pit} unit="money" compact />,
    },
    {
      id: "naive",
      header: "Naive",
      align: "right",
      sort: (r) => r.naive.value,
      format: "money",
      render: (r) => <Num num={r.naive} unit="money" compact />,
    },
    {
      id: "difference",
      header: "Distortion",
      align: "right",
      sort: (r) => r.difference.value,
      format: "money",
      render: (r) => <Num num={r.difference} unit="money" compact direction="neutral" />,
    },
    {
      id: "relative",
      header: "Relative",
      align: "right",
      sort: (r) => r.relative?.value ?? null,
      format: "share",
      render: (r) =>
        r.relative ? (
          <Num num={r.relative} text={percent(r.relative.value, { signed: true })} />
        ) : (
          EMPTY
        ),
    },
  ];
  return (
    <Panel title="Where the distortion sits">
      <DataTable
        key={breakdown.key}
        columns={columns}
        rows={breakdown.rows}
        rowKey={(r) => r.value}
        caption={`Distortion by ${breakdown.label}`}
        exportName={`distortion by ${breakdown.label}`}
        exportScope={scopeOf(data)}
        initialSort={{ id: "difference", desc: true }}
        maxHeight={300}
        toolbar={
          data.by_key.length > 1 && (
            <Segmented
              label="Break down by"
              value={breakdown.key}
              options={data.by_key.map((b) => ({ value: b.key, label: b.label }))}
              onChange={setPicked}
            />
          )
        }
      />
    </Panel>
  );
}

function TimelinePanel({
  data,
  selected,
  onSelect,
}: {
  data: PitResponse;
  selected: Key;
  onSelect: (key: Key) => void;
}) {
  const { meta } = useApp();
  const versions = useMemo(() => versionsOf(data, selected), [data, selected]);
  const option = useMemo(() => timelineOption(versions, data.period), [versions, data.period]);
  const valuesOf = (name: string) =>
    [...new Set(data.versions.flatMap((v) => v.key[name] ?? []))].sort();
  return (
    <Panel
      title="Validity timeline"
      hint="Each bar is a version, valid_from → valid_to. The tint between a bar and the dashed line is what the naive join gets wrong."
      actions={data.keys.map((name) => (
        <Select
          key={name}
          label={dimensionLabel(meta, name)}
          value={selected[name] ?? ""}
          options={valuesOf(name).map((v) => ({
            value: v,
            label: valueLabel(meta, name, v),
            hint: valueId(meta, name, v),
          }))}
          onChange={(v) => {
            onSelect({ ...selected, [name]: v });
          }}
        />
      ))}
    >
      {versions.length === 0 ? (
        <EmptyState title="No versions for this key" />
      ) : (
        <>
          <Chart
            option={option}
            height={280}
            label={`Versions of ${segmentLabel(meta, selected)}: ${versions
              .map((v) => `${byUnit(v.rate.value, "money")} ${validity(v)}`)
              .join("; ")}`}
          />
          <p className="mt-1 text-xs text-ink-muted">
            {versions.length} versions. The blue bar is the current one.
          </p>
        </>
      )}
    </Panel>
  );
}

function DiscrepancyPanel({ data, onSelect }: { data: PitResponse; onSelect: (key: Key) => void }) {
  const { meta } = useApp();
  const [search, setSearch] = useState("");
  // A short period can end the list with keys where both valuations agree.
  const all = data.top_discrepancies.filter((r) => Math.abs(r.difference.value) >= 0.005);
  const needle = search.trim().toLowerCase();
  const rows = all.filter((r) =>
    [
      month(r.month),
      r.month,
      // Both the name and the id find a row.
      ...Object.entries(r.key).map(([dim, value]) => valueWithId(meta, dim, value)),
    ]
      .join(" ")
      .toLowerCase()
      .includes(needle),
  );
  const columns: Column<PitDiscrepancy>[] = [
    {
      id: "month",
      header: "Month",
      sort: (r) => r.month,
      format: "month",
      render: (r) => month(r.month),
    },
    ...data.keys.map((name) => ({
      id: name,
      header: dimensionLabel(meta, name),
      sort: (r: PitDiscrepancy) => valueLabel(meta, name, r.key[name] ?? ""),
      value: (r: PitDiscrepancy) => valueWithId(meta, name, r.key[name] ?? ""),
      render: (r: PitDiscrepancy) => valueLabel(meta, name, r.key[name] ?? ""),
    })),
    {
      id: "quantity",
      header: "Days",
      align: "right",
      sort: (r) => r.quantity.value,
      format: "days",
      render: (r) => <Num num={r.quantity} unit="count" />,
    },
    {
      id: "pit",
      header: "PIT (Truth)",
      align: "right",
      sort: (r) => r.pit.value,
      format: "money",
      render: (r) => <Num num={r.pit} unit="money" digits={0} />,
    },
    {
      id: "naive",
      header: "Naive",
      align: "right",
      sort: (r) => r.naive.value,
      format: "money",
      render: (r) => <Num num={r.naive} unit="money" digits={0} />,
    },
    {
      id: "difference",
      header: "Distortion",
      align: "right",
      sort: (r) => r.difference.value,
      format: "money",
      render: (r) => <Num num={r.difference} unit="money" digits={0} direction="neutral" />,
    },
    {
      id: "relative",
      header: "Relative",
      align: "right",
      sort: (r) => r.relative?.value ?? null,
      format: "share",
      render: (r) =>
        r.relative ? (
          <Num num={r.relative} text={percent(r.relative.value, { signed: true })} />
        ) : (
          EMPTY
        ),
    },
    {
      id: "timeline",
      header: "Versions",
      render: (r) => (
        <button
          type="button"
          className="rounded-xs text-accent hover:underline"
          aria-label={`Show versions of ${segmentLabel(meta, r.key)}`}
          onClick={() => {
            onSelect(r.key);
          }}
        >
          Show
        </button>
      ),
    },
  ];
  return (
    <Panel
      title="Largest discrepancies"
      hint={
        data.top_discrepancies.length >= TOP
          ? `The ${number(all.length)} largest month and key pairs. The API returns no more than ${number(TOP)}, so the search and the report cover only these rows; the totals above cover all.`
          : "Every month and key pair with a difference."
      }
    >
      <DataTable
        columns={columns}
        rows={rows}
        rowKey={(r) => `${r.month}:${Object.values(r.key).join(":")}`}
        caption="Largest discrepancies between PIT and naive valuation"
        exportName="largest discrepancies"
        exportScope={{
          facts: [
            ...(scopeOf(data).facts ?? []),
            ...(needle ? [["Search", search.trim()] as [string, string]] : []),
          ],
        }}
        empty={
          <EmptyState title="Nothing found">
            {needle
              ? "No row matches the search. Clear it to see all rows."
              : "Both valuations agree in this period."}
          </EmptyState>
        }
        toolbar={
          <>
            <label className="inline-flex h-8 items-center gap-2 rounded border border-line-strong/60 bg-surface px-2.5 text-sm">
              <Search aria-hidden className="size-4 text-ink-muted" />
              <span className="sr-only">Search the discrepancies</span>
              <input
                type="search"
                value={search}
                placeholder={["Month", ...data.keys.map((k) => dimensionLabel(meta, k))].join(", ")}
                onChange={(e) => {
                  setSearch(e.currentTarget.value);
                }}
                className="w-48 bg-transparent placeholder:text-ink-muted"
              />
            </label>
            <span role="status" className="text-xs text-ink-muted">
              {rows.length} of {all.length} rows
            </span>
          </>
        }
      />
    </Panel>
  );
}

function Results({ data }: { data: PitResponse }) {
  const [picked, setPicked] = useState<Key | null>(null);
  // Start from the key with the largest distortion.
  const fallback = data.top_discrepancies[0]?.key ?? data.versions[0]?.key ?? {};
  const selected = picked ?? fallback;
  const distortion = useMemo(() => distortionOption(data), [data]);
  return (
    <div className="space-y-5">
      <Verdict data={data} />
      <div className="grid gap-4 xl:grid-cols-2">
        <Panel
          title="Distortion per month"
          hint="Naive minus PIT. Above zero the past looks better than it was."
        >
          <Chart option={distortion} height={300} label="Naive minus PIT valuation per month" />
          <ChartTable
            columns={MONTHLY}
            rows={data.monthly}
            rowKey={(r) => r.month}
            caption="Valuations per month"
            exportName="distortion per month"
            exportScope={scopeOf(data)}
          />
        </Panel>
        <BreakdownPanel data={data} />
      </div>
      <TimelinePanel data={data} selected={selected} onSelect={setPicked} />
      <DiscrepancyPanel data={data} onSelect={setPicked} />
      <Notices notices={data.notices} />
    </div>
  );
}

export function PitPage() {
  const { meta, url } = useApp();
  const audit = url.get("audit_id") ?? meta.audits[0]?.id;
  const request: PitQuery = {
    top: TOP,
    ...(audit ? { audit_id: audit } : {}),
    ...(url.profile ? { profile: url.profile } : {}),
    ...(url.filtersText ? { filters: url.filtersText } : {}),
    // Without explicit dates the API audits its own default, the last 12 months.
    ...url.auditPeriod,
  };
  const query = usePitQuery(request);
  return (
    <div className="space-y-4">
      <Segmented
        label="Audited dimension"
        value={audit ?? ""}
        options={meta.audits.map((a) => ({ value: a.id, label: a.label }))}
        onChange={(id) => {
          url.patch({ audit_id: id });
        }}
      />
      <QueryState
        query={query}
        height={640}
        empty={(d) =>
          d.totals.quantity.value === 0 && (
            <EmptyState title="Nothing to audit">
              No records in this period and selection. Choose another period or remove a filter.
            </EmptyState>
          )
        }
      >
        {(d) => <Results key={d.audit} data={d} />}
      </QueryState>
    </div>
  );
}
