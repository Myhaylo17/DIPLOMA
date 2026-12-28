/** Small pieces that every step of the wizard uses. */
import { Check, CircleAlert } from "lucide-react";
import { type ReactNode, useEffect, useRef } from "react";
import { ApiError } from "@/api/client";
import { cn } from "@/lib/utils";

const STEPS = ["Upload", "Map columns", "Build & verify"];

export function Stepper({ step }: { step: number }) {
  return (
    <ol aria-label="Steps" className="mt-4 flex flex-wrap items-center gap-x-6 gap-y-2 text-sm">
      {STEPS.map((label, i) => (
        <li
          key={label}
          {...(i === step ? { "aria-current": "step" as const } : {})}
          className={cn(
            "flex items-center gap-2",
            i === step ? "font-medium text-ink" : "text-ink-muted max-sm:sr-only",
          )}
        >
          <span
            aria-hidden
            className={cn(
              "flex size-6 items-center justify-center rounded-full border text-xs font-medium",
              i === step && "border-accent bg-accent text-white",
              i < step && "border-accent bg-accent-tint text-accent",
              i > step && "border-line-strong/60",
            )}
          >
            {i < step ? <Check className="size-3.5" /> : i + 1}
          </span>
          {label}
          {i < step && <span className="sr-only">(done)</span>}
          {i === step && (
            <span aria-hidden className="text-xs font-normal text-ink-muted sm:hidden">
              Step {i + 1} of {STEPS.length}
            </span>
          )}
        </li>
      ))}
    </ol>
  );
}

/** The heading of a step takes the focus when the step appears, so that a reader knows of it. */
export function StepHeading({ children }: { children: ReactNode }) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus({ preventScroll: true });
  }, []);
  return (
    <h3
      ref={heading}
      tabIndex={-1}
      className="font-display text-base font-semibold focus:outline-none"
    >
      {children}
    </h3>
  );
}

/** Something was refused: the reason in the words of the API or of the check, and a way on. */
export function Refusal({
  id,
  error,
  children,
}: {
  id?: string;
  error: string | Error;
  children?: ReactNode;
}) {
  const trace = error instanceof ApiError ? error.traceId : null;
  return (
    <div
      id={id}
      role="alert"
      className="flex gap-3 rounded border border-negative/30 bg-negative-tint p-3"
    >
      <CircleAlert aria-hidden className="mt-0.5 size-4.5 shrink-0 text-negative" />
      <div className="min-w-0 space-y-2">
        <p className="font-medium wrap-anywhere">
          {typeof error === "string" ? error : error.message}
        </p>
        {trace && (
          <p className="font-mono text-xs break-all text-ink-muted select-all">trace_id {trace}</p>
        )}
        {children && <div className="flex flex-wrap gap-2">{children}</div>}
      </div>
    </div>
  );
}

/** The buttons of a step stay in view while a long step scrolls behind them. */
export function Actions({ children }: { children: ReactNode }) {
  return (
    <div className="sticky -bottom-5 z-10 -mx-5 mt-5 -mb-5 flex flex-wrap items-center justify-end gap-2 border-t border-line bg-surface px-5 py-3 max-sm:-bottom-4 max-sm:-mx-4 max-sm:-mb-4 max-sm:px-4">
      {children}
    </div>
  );
}
