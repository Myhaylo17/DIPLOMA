/** Small pieces that both steps of the sign-in window use. */
import type { ComponentProps, ReactNode } from "react";
import { ApiError, hasCode } from "@/api/client";
import { cn } from "@/lib/utils";

/** A number that the API put into the details of an error. */
export function detail(error: unknown, name: string): number | null {
  const value = error instanceof ApiError ? error.details[name] : undefined;
  return typeof value === "number" ? value : null;
}

/** How long the server wants us to wait for the next code; `null` if that is not the trouble. */
export const waitOf = (error: unknown): number | null =>
  hasCode(error, "otp_rate_limited") ? (detail(error, "retry_after_seconds") ?? 60) : null;

interface FieldProps extends ComponentProps<"input"> {
  id: string;
  label: string;
  /** Ids of the texts that explain the field. */
  describedBy?: string;
  /** What is wrong; read out when it appears and again together with the field. */
  error: ReactNode;
}

export function Field({ id, label, describedBy, error, className, ...input }: FieldProps) {
  const errorId = `${id}-error`;
  return (
    <div className="space-y-1.5">
      <label htmlFor={id} className="block text-sm font-medium">
        {label}
      </label>
      <input
        id={id}
        required
        // The window has other controls before the field, and Radix would focus the first of them.
        autoFocus
        aria-invalid={Boolean(error)}
        aria-describedby={[describedBy, error ? errorId : undefined].filter(Boolean).join(" ")}
        className={cn(
          "h-9 w-full rounded border border-line-strong bg-surface px-2.5 text-sm aria-invalid:border-negative max-sm:text-base",
          className,
        )}
        {...input}
      />
      {error && (
        <p id={errorId} role="alert" className="text-sm wrap-anywhere text-negative">
          {error}
        </p>
      )}
    </div>
  );
}
