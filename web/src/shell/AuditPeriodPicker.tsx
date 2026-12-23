import { type SubmitEvent, useState } from "react";
import type { MetaSchema } from "@/api/types";
import { FilterPopover } from "@/components/Popover";
import { Button } from "@/components/ui/button";
import { addDays, addMonths, period } from "@/lib/format";
import type { AuditPeriod } from "@/state/urlState";

/** What the API audits when the link names no dates. */
const DEFAULT_MONTHS = 12;

const PRESETS = [
  { label: "Last month", months: 1 },
  { label: "Last 3 months", months: 3 },
  { label: "Last 12 months", months: DEFAULT_MONTHS },
];

interface AuditPeriodPickerProps {
  meta: MetaSchema;
  value: AuditPeriod | null;
  onChange: (period: AuditPeriod) => void;
}

/** One period for the audit, apart from the P0/P1 pair of the other pages. */
export function AuditPeriodPicker({ meta, value, onChange }: AuditPeriodPickerProps) {
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { first_day, last_day, first_month, months_end } = meta.data_span;
  const lastMonths = (months: number): AuditPeriod => {
    const from = addMonths(months_end, -months);
    return { period_from: from < first_month ? first_month : from, period_to: months_end };
  };
  const shown = value ?? lastMonths(DEFAULT_MONTHS);
  const limits = { min: first_day ?? first_month, max: last_day ?? addDays(months_end, -1) };

  const apply = (next: AuditPeriod) => {
    setError(null);
    setOpen(false);
    onChange(next);
  };
  const submit = (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const read = (name: string) => {
      const field = data.get(name);
      return typeof field === "string" ? field : "";
    };
    // Shown with the last day included; stored half-open.
    const next = { period_from: read("audit_from"), period_to: addDays(read("audit_to"), 1) };
    if (next.period_from >= next.period_to) {
      setError("The period must end on or after its first day.");
      return;
    }
    apply(next);
  };

  const field = (name: string, label: string, day: string) => (
    <label className="text-xs text-ink-muted">
      {label}
      <input
        type="date"
        name={name}
        required
        {...limits}
        defaultValue={day}
        className="mt-0.5 block h-8 w-full rounded border border-line-strong/60 bg-surface px-2 text-sm text-ink"
      />
    </label>
  );

  return (
    <FilterPopover
      label="Audited period"
      value={value ? period(value.period_from, value.period_to) : `Last ${DEFAULT_MONTHS} months`}
      active={value !== null}
      open={open}
      onOpenChange={setOpen}
    >
      <div className="flex w-[300px] flex-col gap-3">
        <ul className="space-y-0.5">
          {PRESETS.map(({ label, months }) => {
            const preset = lastMonths(months);
            return (
              <li key={label}>
                <button
                  type="button"
                  className="w-full rounded px-2 py-1.5 text-left hover:bg-accent-tint"
                  onClick={() => {
                    apply(preset);
                  }}
                >
                  {label}
                  <span className="block text-xs text-ink-muted">
                    {period(preset.period_from, preset.period_to)}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
        <form onSubmit={submit} className="grid grid-cols-2 gap-2 border-t border-line pt-3">
          {field("audit_from", "From", shown.period_from)}
          {field("audit_to", "To", addDays(shown.period_to, -1))}
          {error && (
            <p role="alert" className="col-span-2 text-xs text-negative">
              {error}
            </p>
          )}
          <Button type="submit" variant="default" className="col-span-2">
            Apply dates
          </Button>
        </form>
      </div>
    </FilterPopover>
  );
}
