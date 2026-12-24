import { useId } from "react";

interface SegmentedProps<T extends string> {
  label: string;
  value: T;
  options: { value: T; label: string }[];
  onChange: (value: T) => void;
}

/**
 * Two to four exclusive options side by side. Native radio buttons under the labels: the browser
 * itself makes the arrow keys choose, however short the key press is.
 */
export function Segmented<T extends string>({
  label,
  value,
  options,
  onChange,
}: SegmentedProps<T>) {
  const name = useId();
  return (
    <div
      role="radiogroup"
      aria-label={label}
      data-print="hide"
      className="inline-flex min-h-8 max-w-full flex-wrap rounded border border-line-strong/60 bg-surface p-0.5"
    >
      {options.map((o) => (
        <label
          key={o.value}
          className="relative flex h-6.5 items-center rounded-xs px-2.5 text-sm whitespace-nowrap text-ink-muted hover:text-ink has-checked:bg-accent has-checked:font-medium has-checked:text-white has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-accent"
        >
          <input
            type="radio"
            name={name}
            value={o.value}
            checked={o.value === value}
            onChange={() => {
              onChange(o.value);
            }}
            className="absolute inset-0 m-0 cursor-pointer opacity-0"
          />
          {o.label}
        </label>
      ))}
    </div>
  );
}
