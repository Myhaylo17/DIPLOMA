import type { Num as NumValue } from "@/api/types";
import { useExplain } from "@/explain/context";
import { arrow, byUnit, changeByUnit, EMPTY, type NumberStyle, type Unit } from "@/lib/format";
import { cn } from "@/lib/utils";

interface NumProps extends NumberStyle {
  num: NumValue | null | undefined;
  unit?: Unit;
  /** Overrides the text; the number stays explainable. */
  text?: string;
  /** Shows arrow, sign and colour. `neutral` keeps arrow and sign without a verdict. */
  direction?: "good-up" | "good-down" | "neutral";
  className?: string;
  /** What the number is, for screen readers. */
  label?: string;
}

/** Tone of a signed value; a value that rounds to nothing has none. */
export function toneClass(value: number, direction: NonNullable<NumProps["direction"]>): string {
  if (direction === "neutral" || value === 0) return "text-ink";
  const good = direction === "good-up" ? value > 0 : value < 0;
  return good ? "text-positive" : "text-negative";
}

/**
 * A number of the API. A click or Enter opens "Explain this number" with its `explain_key`.
 * Numbers without a key must not use this component, so that nothing looks clickable in vain.
 */
export function Num({ num, unit, text, direction, className, label, ...style }: NumProps) {
  const explain = useExplain();
  if (!num) return <span className={cn("text-ink-muted", className)}>{EMPTY}</span>;
  const shown = text ?? (direction ? changeByUnit : byUnit)(num.value, unit, style);
  const flat = !/[1-9]/.test(shown) && !shown.includes("n/m");
  return (
    <button
      type="button"
      data-num
      aria-label={`${label ? `${label}: ` : ""}${shown}. Explain this number`}
      onClick={(event) => {
        event.stopPropagation();
        explain(num.explain_key);
      }}
      className={cn(
        // Dotted at rest says "this opens"; the hover changes paint only, never the size.
        "rounded-xs tabular-nums lining-nums underline decoration-line-strong/60 decoration-dotted decoration-1 underline-offset-4 hover:bg-accent-tint/60 hover:decoration-accent hover:decoration-solid focus-visible:decoration-accent focus-visible:decoration-solid",
        direction && toneClass(flat ? 0 : num.value, direction),
        className,
      )}
    >
      {direction && (
        <span aria-hidden className="mr-0.5 text-[0.75em]">
          {arrow(flat ? 0 : num.value)}
        </span>
      )}
      {shown}
    </button>
  );
}
