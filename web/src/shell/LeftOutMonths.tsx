import { TriangleAlert } from "lucide-react";
import type { MetaSchema } from "@/api/types";
import { count, date, month } from "@/lib/format";

/**
 * Months of an uploaded file that no comparison holds, because the file does not cover them from
 * the first day to the last (ADR-0030). It stays on every page of the data set, also on paper:
 * without it the totals of the file and of the pages disagree and nothing says why.
 */
export function LeftOutMonths({ meta }: { meta: MetaSchema }) {
  const { left_out_months: months } = meta.data_span;
  if (months.length === 0) return null;
  const one = months.length === 1;
  return (
    <section
      aria-label="Incomplete months"
      className="mb-4 flex items-start gap-2 rounded-card border border-warning/40 bg-warning-tint px-4 py-3 text-sm text-warning"
    >
      <TriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
      <div className="min-w-0">
        <p className="font-medium">
          {one ? "One incomplete month is" : `${months.length} incomplete months are`} not part of
          the monthly figures
        </p>
        <ul className="mt-1">
          {months.map((m) => (
            <li key={m.month}>
              {month(m.month)}: the file has {count(m.rows, "row")}, dated{" "}
              {m.first_day === m.last_day
                ? date(m.first_day)
                : `${date(m.first_day)} to ${date(m.last_day)}`}
            </li>
          ))}
        </ul>
        <p className="mt-1">
          Part of a month against a whole one would look like a fall. If nothing happened on the
          missing days, add a row with a zero value for the first or the last day of the month and
          upload the file again.
        </p>
      </div>
    </section>
  );
}
