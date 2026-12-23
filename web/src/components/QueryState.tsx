import type { UseQueryResult } from "@tanstack/react-query";
import { CircleAlert, Inbox } from "lucide-react";
import type { ReactNode } from "react";
import { ApiError } from "@/api/client";
import { cn } from "@/lib/utils";
import { Button } from "./ui/button";

export function Skeleton({ className }: { className?: string }) {
  return <div className={cn("animate-pulse rounded bg-line/70", className)} />;
}

export function LoadingState({ height = 240 }: { height?: number }) {
  return (
    <div role="status" aria-label="Loading" className="space-y-3" style={{ minHeight: height }}>
      <Skeleton className="h-4 w-1/3" />
      <Skeleton className="w-full" />
      <div style={{ height: Math.max(height - 40, 40) }}>
        <Skeleton className="h-full w-full" />
      </div>
    </div>
  );
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-1 px-6 py-10 text-center">
      <Inbox aria-hidden className="mb-1 size-6 text-line-strong" />
      <p className="font-medium">{title}</p>
      {children && <div className="max-w-prose text-ink-muted">{children}</div>}
    </div>
  );
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const api = error instanceof ApiError ? error : null;
  return (
    <div role="alert" className="flex gap-3 rounded border border-negative/30 bg-negative-tint p-4">
      <CircleAlert aria-hidden className="mt-0.5 size-5 shrink-0 text-negative" />
      <div className="min-w-0 space-y-1.5">
        <p className="font-medium">
          {error instanceof Error ? error.message : "Unexpected error."}
        </p>
        <p className="font-mono text-xs text-ink-muted">
          {api ? `${api.code}${api.status ? ` · HTTP ${api.status}` : ""}` : "client_error"}
          {api?.traceId && (
            <>
              {" "}
              · trace_id <span className="break-all select-all">{api.traceId}</span>
            </>
          )}
        </p>
        {onRetry && <Button onClick={onRetry}>Try again</Button>}
      </div>
    </div>
  );
}

interface QueryStateProps<T> {
  query: UseQueryResult<T>;
  height?: number;
  /** Returns the empty state when there is nothing to show. */
  empty?: (data: T) => ReactNode;
  children: (data: T) => ReactNode;
}

/** Loading, error and empty states of a query in one place; old data stays, marked as updating. */
export function QueryState<T>({ query, height, empty, children }: QueryStateProps<T>) {
  if (query.isError) {
    return <ErrorState error={query.error} onRetry={() => void query.refetch()} />;
  }
  if (query.data === undefined) return <LoadingState {...(height ? { height } : {})} />;
  const nothing = empty?.(query.data);
  return (
    <div aria-busy={query.isPlaceholderData}>
      {/* Not by dimming: faded text fails the contrast that WCAG AA asks for. */}
      {query.isPlaceholderData && (
        <div className="sticky top-24 z-20 h-0 text-right">
          <span
            role="status"
            className="updating inline-block rounded bg-accent px-2 py-0.5 text-xs font-medium text-white shadow"
          >
            Updating…
          </span>
        </div>
      )}
      {nothing ? nothing : children(query.data)}
    </div>
  );
}
