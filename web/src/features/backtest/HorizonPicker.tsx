import { useState } from "react";
import type { MetaSchema } from "@/api/types";
import { Select } from "@/components/Select";
import { Button } from "@/components/ui/button";
import { addMonths, month } from "@/lib/format";

/** A horizon longer than a year would overlap its own base (ADR-0022). */
export const MAX_MONTHS = 12;

/** Whole months from `a` to `b`, both first days of a month. */
const monthsBetween = (a: string, b: string): number =>
  (Number(b.slice(0, 4)) - Number(a.slice(0, 4))) * 12 +
  Number(b.slice(5, 7)) -
  Number(a.slice(5, 7));

interface HorizonPickerProps {
  meta: MetaSchema;
  /** The horizon on screen, half-open. */
  value: { start: string; end: string };
  /** The link names its own horizon. */
  custom: boolean;
  onApply: (start: string, end: string) => void;
  onReset: () => void;
}

/** Whole months, first to last. The link stores them half-open, like every other period. */
export function HorizonPicker({ meta, value, custom, onApply, onReset }: HorizonPickerProps) {
  const [first, setFirst] = useState(value.start);
  const [last, setLast] = useState(addMonths(value.end, -1));
  const [error, setError] = useState<string | null>(null);
  const { first_month, last_month } = meta.data_span;
  const options = Array.from({ length: monthsBetween(first_month, last_month) + 1 }, (_, i) => {
    const start = addMonths(first_month, i);
    return { value: start, label: month(start) };
  });
  const count = monthsBetween(first, last) + 1;

  const apply = () => {
    if (count < 1) {
      setError("The last month cannot come before the first.");
      return;
    }
    if (count > MAX_MONTHS) {
      setError(`A horizon has at most ${MAX_MONTHS} months; this one has ${count}.`);
      return;
    }
    setError(null);
    onApply(first, addMonths(last, 1));
  };

  return (
    <section aria-label="Horizon" className="flex flex-wrap items-center gap-x-3 gap-y-2">
      <Select label="First month" value={first} options={options} onChange={setFirst} />
      <Select label="Last month" value={last} options={options} onChange={setLast} />
      <span className="text-sm text-ink-muted">
        {count > 0 ? `${count} ${count === 1 ? "month" : "months"}` : ""}
      </span>
      <Button variant="default" onClick={apply}>
        Apply horizon
      </Button>
      {custom && <Button onClick={onReset}>Default horizon</Button>}
      {error && (
        <p role="alert" className="w-full text-sm text-negative">
          {error}
        </p>
      )}
    </section>
  );
}
