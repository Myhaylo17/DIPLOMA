import { type Ref } from "react";
import type { ConcentrationResponse, SharedBreakdown as Breakdown } from "@/api/types";
import { type Column, DataTable } from "@/components/DataTable";
import { Notices } from "@/components/Notices";
import { Num } from "@/components/Num";
import { period, relativeChange } from "@/lib/format";

/** The notice that belongs to these figures: the length of the periods alone moves them. */
export const LENGTH_NOTICE = "period_length_mismatch";

/** The measures behind a shared factor; none for a factor that has no such measure. */
export const breakdownsOf = (data: ConcentrationResponse, factor: string): Breakdown[] =>
  data.shared_factor_breakdown.filter((b) => b.factors.includes(factor));

type Row = Breakdown["rows"][number];
/** What a row and the total have in common. */
type Line = Breakdown["total"];
type ColumnId = keyof Line;

const COLUMNS = ["p0", "p1", "delta", "delta_pct"] as const satisfies ColumnId[];

interface FigureProps {
  line: Line;
  id: ColumnId;
  unit: string;
  name: string;
}

/**
 * The name of a measure of days says what it counts, so the cells hold bare numbers and fit.
 * A rise of such a measure is neither good nor bad by itself: arrow and sign, no verdict.
 */
function Figure({ line, id, unit, name }: FigureProps) {
  if (id === "delta_pct") {
    return (
      <Num
        num={line.delta_pct}
        text={relativeChange(line.delta_pct?.value ?? null, line.p0.value)}
        direction="neutral"
        label={name}
      />
    );
  }
  return (
    <Num
      num={line[id]}
      unit={unit === "days" ? "count" : unit}
      label={name}
      {...(id === "delta" ? { direction: "neutral" as const } : {})}
    />
  );
}

function Measure({ data, item }: { data: ConcentrationResponse; item: Breakdown }) {
  const headers: Record<ColumnId, string> = {
    p0: `P0, ${period(data.base.start, data.base.end)}`,
    p1: `P1, ${period(data.comparison.start, data.comparison.end)}`,
    delta: "Change",
    delta_pct: "Change, %",
  };
  const columns: Column<Row>[] = [
    {
      id: "value",
      header: item.dimension_label,
      sort: (r) => r.label,
      render: (r) => r.label,
    },
    ...COLUMNS.map((id): Column<Row> => ({
      id,
      header: headers[id],
      align: "right",
      sort: (r) => r[id]?.value ?? null,
      render: (r) => (
        <Figure line={r} id={id} unit={item.unit} name={`${r.label}, ${headers[id]}`} />
      ),
    })),
  ];
  const title = `${item.measure_label} by ${item.dimension_label}`;
  return (
    <div className="min-w-0">
      <h4 className="mb-1.5 text-sm font-medium">{title}</h4>
      <DataTable
        columns={columns}
        rows={item.rows}
        rowKey={(r) => r.value}
        caption={title}
        footer={
          <tfoot>
            <tr className="bg-sunken font-semibold">
              <th scope="row" className="border-t border-line px-3 py-1.5 text-left">
                Total
              </th>
              {COLUMNS.map((id) => (
                <td
                  key={id}
                  className="border-t border-line px-3 py-1.5 text-right whitespace-nowrap"
                >
                  <Figure
                    line={item.total}
                    id={id}
                    unit={item.unit}
                    name={`Total, ${headers[id]}`}
                  />
                </td>
              ))}
            </tr>
          </tfoot>
        }
      />
    </div>
  );
}

interface SharedBreakdownProps {
  data: ConcentrationResponse;
  factor: string;
  /** The factor as the page names it. */
  label: string;
  ref?: Ref<HTMLElement>;
}

/**
 * Where the measures behind a shared factor changed (A-053). The factor itself has one value for
 * the whole selection, so this is no split of its effect, and the text says so.
 */
export function SharedBreakdown({ data, factor, label, ref }: SharedBreakdownProps) {
  const items = breakdownsOf(data, factor);
  if (items.length === 0) return null;
  const notices = data.notices.filter((n) => n.code === LENGTH_NOTICE);
  const title = `What changed behind ${label}`;
  return (
    <section
      ref={ref}
      aria-label={title}
      tabIndex={-1}
      data-testid="shared-breakdown"
      className="mt-4 scroll-mt-24 space-y-3 rounded border-line sm:border sm:p-3"
    >
      <div>
        <h3 className="font-medium">{title}</h3>
        <p className="max-w-prose text-sm text-ink-muted">
          Each row is the change of the measure itself, not a split of the effect of {label}.
        </p>
      </div>
      {notices.length > 0 && (
        <div>
          <Notices notices={notices} />
          <p className="mt-0.5 pl-5 text-xs text-ink-muted">
            A longer or shorter period alone changes every row below.
          </p>
        </div>
      )}
      <div className="grid gap-4 xl:grid-cols-2">
        {items.map((item) => (
          <Measure key={item.measure} data={data} item={item} />
        ))}
      </div>
    </section>
  );
}
