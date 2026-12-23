import { type SubmitEvent, useState } from "react";
import type { MetaSchema } from "@/api/types";
import { FilterPopover } from "@/components/Popover";
import { Button } from "@/components/ui/button";
import { addDays, addMonths, period } from "@/lib/format";
import type { Periods } from "@/state/urlState";

export interface Preset {
  label: string;
  periods: Periods;
}

/** Period pairs relative to the last complete month of the data, never to today's date. */
export function presets(meta: MetaSchema): Preset[] {
  const { last_month: last, months_end: end, first_month: first } = meta.data_span;
  const pair = (label: string, months: number, shift: number): Preset => {
    const from = addMonths(end, -months);
    return {
      label,
      periods: {
        base_from: addMonths(from, -shift),
        base_to: addMonths(end, -shift),
        period_from: from,
        period_to: end,
      },
    };
  };
  return [
    pair("Last month vs previous month", 1, 1),
    pair("Last month vs same month last year", 1, 12),
    pair("Last 3 months vs previous 3", 3, 3),
    pair("Last 12 months vs previous 12", 12, 12),
  ].filter((p) => p.periods.base_from >= first && p.periods.period_from <= last);
}

interface PeriodPickerProps {
  meta: MetaSchema;
  value: Periods;
  explicit: boolean;
  /** The audit reads one period, so P0 is not offered. */
  single?: boolean;
  /** Text on the button when the page uses its own default. */
  fallback?: string;
  onChange: (periods: Periods) => void;
}

const FIELDS = [
  ["base_from", "P0 from"],
  ["base_to", "P0 to"],
  ["period_from", "P1 from"],
  ["period_to", "P1 to"],
] as const;

export function PeriodPicker({
  meta,
  value,
  explicit,
  single = false,
  fallback,
  onChange,
}: PeriodPickerProps) {
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { first_day, last_day, first_month, months_end } = meta.data_span;
  const min = first_day ?? first_month;
  const max = last_day ?? addDays(months_end, -1);

  const apply = (periods: Periods) => {
    setError(null);
    setOpen(false);
    onChange(periods);
  };

  const submit = (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const read = (name: string) => {
      const field = data.get(name);
      return typeof field === "string" ? field : "";
    };
    // Shown with the last day included; stored half-open.
    const next: Periods = {
      base_from: single ? value.base_from : read("base_from"),
      base_to: single ? value.base_to : addDays(read("base_to"), 1),
      period_from: read("period_from"),
      period_to: addDays(read("period_to"), 1),
    };
    if (next.base_from >= next.base_to || next.period_from >= next.period_to) {
      setError("A period must end on or after its first day.");
      return;
    }
    apply(next);
  };

  const p1 = period(value.period_from, value.period_to);
  const text = single
    ? explicit
      ? p1
      : (fallback ?? p1)
    : `${period(value.base_from, value.base_to)} → ${p1}`;

  return (
    <FilterPopover
      label={single ? "Audited period" : "Period (P0 vs P1)"}
      value={text}
      active={explicit}
      open={open}
      onOpenChange={setOpen}
    >
      <div className="flex w-[340px] flex-col gap-3">
        <ul className="space-y-0.5">
          {presets(meta).map((p) => (
            <li key={p.label}>
              <button
                type="button"
                className="w-full rounded px-2 py-1.5 text-left hover:bg-accent-tint"
                onClick={() => {
                  apply(p.periods);
                }}
              >
                {p.label}
                <span className="block text-xs text-ink-muted">
                  {period(p.periods.base_from, p.periods.base_to)} →{" "}
                  {period(p.periods.period_from, p.periods.period_to)}
                </span>
              </button>
            </li>
          ))}
        </ul>
        <form onSubmit={submit} className="grid grid-cols-2 gap-2 border-t border-line pt-3">
          {FIELDS.filter(([name]) => !single || name.startsWith("period")).map(([name, label]) => (
            <label key={name} className="text-xs text-ink-muted">
              {label}
              <input
                type="date"
                name={name}
                required
                min={min}
                max={max}
                defaultValue={name.endsWith("_to") ? addDays(value[name], -1) : value[name]}
                className="mt-0.5 block h-8 w-full rounded border border-line-strong/60 bg-surface px-2 text-sm text-ink"
              />
            </label>
          ))}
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
