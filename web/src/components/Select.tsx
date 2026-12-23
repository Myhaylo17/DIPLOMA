interface SelectProps {
  label: string;
  value: string;
  options: { value: string; label: string }[];
  onChange: (value: string) => void;
}

/** A native select shown as `Label  value`, like the filters of the top bar. */
export function Select({ label, value, options, onChange }: SelectProps) {
  return (
    <label className="inline-flex h-8 items-center gap-2 rounded border border-line-strong/60 bg-surface pl-2.5 text-sm">
      <span className="text-ink-muted">{label}</span>
      <select
        value={value}
        onChange={(e) => {
          onChange(e.currentTarget.value);
        }}
        className="h-full rounded bg-transparent pr-1.5 font-medium"
      >
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
    </label>
  );
}
