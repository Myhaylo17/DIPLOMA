import { type Ref, useId } from "react";
import { NAME_MAX } from "./rerun";

interface NameFieldProps {
  value: string;
  onChange: (value: string) => void;
  /** What the API says against the name; read with the field. */
  error: string | null;
  ref?: Ref<HTMLInputElement>;
}

/** The name of a scenario with its limit and, next to it, the reason why it was not accepted. */
export function NameField({ value, onChange, error, ref }: NameFieldProps) {
  const id = useId();
  return (
    <>
      <label htmlFor={id} className="block text-sm font-medium">
        Name
      </label>
      <input
        id={id}
        ref={ref}
        // The window has a Close button before the field, and Radix would focus that one.
        autoFocus
        value={value}
        required
        maxLength={NAME_MAX}
        aria-invalid={error !== null}
        aria-describedby={`${id}-limit${error === null ? "" : ` ${id}-error`}`}
        // An old name is there to be replaced or corrected.
        onFocus={(e) => {
          e.currentTarget.select();
        }}
        onChange={(e) => {
          onChange(e.currentTarget.value);
        }}
        className="h-9 w-full rounded border border-line-strong bg-surface px-2.5 text-sm aria-invalid:border-negative"
      />
      <p id={`${id}-limit`} className="text-xs text-ink-muted">
        Up to {NAME_MAX} characters.
      </p>
      {error !== null && (
        <p id={`${id}-error`} role="alert" className="text-sm text-negative">
          {error}
        </p>
      )}
    </>
  );
}
