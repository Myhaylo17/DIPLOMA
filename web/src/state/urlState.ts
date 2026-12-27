/**
 * Everything a shared link must reproduce lives in the URL search params, under the names the
 * API uses (`metric_id`, `period_from`, `filters`, ...). Periods are half-open (A-027), `filters`
 * and `levers` are JSON (A-028).
 */
import { useCallback, useMemo } from "react";
import { useSearchParams } from "react-router-dom";
import type { MetaSchema } from "@/api/types";
import { addMonths } from "@/lib/format";

export type Filters = Record<string, string[]>;
export type Levers = Record<string, Record<string, number>>;

export interface Periods {
  base_from: string;
  base_to: string;
  period_from: string;
  period_to: string;
}

export interface AuditPeriod {
  period_from: string;
  period_to: string;
}

export const PERIOD_KEYS = ["base_from", "base_to", "period_from", "period_to"] as const;

/** Everything in a link that names things of one profile; cleared when the profile changes. */
export const NO_SCOPE = {
  metric_id: undefined,
  filters: undefined,
  levers: undefined,
  base_from: undefined,
  base_to: undefined,
  period_from: undefined,
  period_to: undefined,
  audit_from: undefined,
  audit_to: undefined,
  bridge_from: undefined,
  bridge_to: undefined,
  zero_mode: undefined,
  segment: undefined,
  elasticity: undefined,
  batch_id: undefined,
  rule_code: undefined,
  audit_id: undefined,
  base_version: undefined,
  release_month: undefined,
  rules: undefined,
  map_x: undefined,
  map_y: undefined,
  conc_dims: undefined,
  conc_scope: undefined,
  conc_zoom: undefined,
  outcome: undefined,
  backtest_from: undefined,
  backtest_to: undefined,
} as const;

/** Parses `filters`; `null` when the text is not a map of non-empty string lists. */
export function parseFilters(text: string | null): Filters | null {
  if (!text) return {};
  try {
    const data: unknown = JSON.parse(text);
    if (typeof data !== "object" || data === null || Array.isArray(data)) return null;
    const out: Filters = {};
    for (const [dim, values] of Object.entries(data)) {
      if (!Array.isArray(values) || values.length === 0) return null;
      if (!values.every((v): v is string => typeof v === "string")) return null;
      out[dim] = values;
    }
    return out;
  } catch {
    return null;
  }
}

/** Parses `segment`, one value per dimension; anything malformed marks nothing. */
export function parseSegment(text: string | null | undefined): Record<string, string> | null {
  if (!text) return null;
  try {
    const data: unknown = JSON.parse(text);
    if (typeof data !== "object" || data === null || Array.isArray(data)) return null;
    const entries = Object.entries(data);
    const valid = entries.length > 0 && entries.every(([, v]) => typeof v === "string");
    return valid ? (data as Record<string, string>) : null;
  } catch {
    return null;
  }
}

export function encodeSegment(segment: Record<string, string>): string {
  return JSON.stringify(
    Object.fromEntries(Object.entries(segment).sort(([a], [b]) => a.localeCompare(b))),
  );
}

/** Parses `levers`; anything malformed is dropped because the page can start from the baseline. */
export function parseLevers(text: string | null | undefined): Levers {
  if (!text) return {};
  try {
    const data: unknown = JSON.parse(text);
    if (typeof data !== "object" || data === null) return {};
    const out: Levers = {};
    for (const [lever, values] of Object.entries(data)) {
      if (typeof values !== "object" || values === null) continue;
      const kept = Object.entries(values as Record<string, unknown>).filter(
        (e): e is [string, number] => typeof e[1] === "number" && Number.isFinite(e[1]),
      );
      if (kept.length > 0) out[lever] = Object.fromEntries(kept);
    }
    return out;
  } catch {
    return {};
  }
}

/** Stable JSON: sorted keys, empty entries dropped; `undefined` when nothing is left. */
export function encodeFilters(filters: Filters): string | undefined {
  const entries = Object.entries(filters)
    .filter(([, values]) => values.length > 0)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([dim, values]) => [dim, [...values].sort()] as const);
  return entries.length > 0 ? JSON.stringify(Object.fromEntries(entries)) : undefined;
}

/** Drops zero levers: a lever at 0 is the baseline. */
export function encodeLevers(levers: Levers): string | undefined {
  const out: Levers = {};
  for (const lever of Object.keys(levers).sort()) {
    const values = Object.entries(levers[lever] ?? {})
      .filter(([, v]) => v !== 0)
      .sort(([a], [b]) => a.localeCompare(b));
    if (values.length > 0) out[lever] = Object.fromEntries(values);
  }
  return Object.keys(out).length > 0 ? JSON.stringify(out) : undefined;
}

/** Months that the bridge over time covers when the link names none. */
export const BRIDGE_MONTHS = 12;

/** The last months that have a month before them, as the API chooses them. */
export function defaultBridgeRange(meta: MetaSchema): AuditPeriod {
  const { first_month, months_end } = meta.data_span;
  const from = addMonths(months_end, -BRIDGE_MONTHS);
  return { period_from: from < first_month ? first_month : from, period_to: months_end };
}

/** The API's default pair: the last complete month against the month before it. */
export function defaultPeriods(meta: MetaSchema): Periods {
  const last = meta.data_span.last_month;
  return {
    base_from: addMonths(last, -1),
    base_to: last,
    period_from: last,
    period_to: addMonths(last, 1),
  };
}

export function useUrlState() {
  const [params, setParams] = useSearchParams();

  const patch = useCallback(
    (changes: Record<string, string | undefined>, options?: { replace?: boolean }) => {
      setParams(
        (current) => {
          const next = new URLSearchParams(current);
          for (const [name, value] of Object.entries(changes)) {
            if (value === undefined || value === "") next.delete(name);
            else next.set(name, value);
          }
          return next;
        },
        { replace: options?.replace ?? false },
      );
    },
    [setParams],
  );

  return useMemo(() => {
    const explicit = PERIOD_KEYS.map((k) => params.get(k));
    const [base_from, base_to, period_from, period_to] = explicit;
    const [bridge_from, bridge_to] = [params.get("bridge_from"), params.get("bridge_to")];
    const [audit_from, audit_to] = [params.get("audit_from"), params.get("audit_to")];
    return {
      profile: params.get("profile") ?? undefined,
      metricId: params.get("metric_id") ?? undefined,
      zeroMode: params.get("zero_mode") ?? undefined,
      filtersText: params.get("filters") ?? undefined,
      filters: parseFilters(params.get("filters")),
      /** Set only when the link names all four dates. */
      periods:
        base_from && base_to && period_from && period_to
          ? { base_from, base_to, period_from, period_to }
          : null,
      /**
       * The audit reads one period. Its own dates come first, then P1 of the pair; picking a year
       * to audit must not turn the comparison of the other pages into a year against a month.
       */
      auditPeriod: ((): AuditPeriod | null => {
        if (audit_from && audit_to) return { period_from: audit_from, period_to: audit_to };
        return period_from && period_to ? { period_from, period_to } : null;
      })(),
      /** Own dates, for the same reason: a range of months is not a P1 to compare. */
      bridgeRange:
        bridge_from && bridge_to ? { period_from: bridge_from, period_to: bridge_to } : null,
      /** The tree page shows the bridge over months instead of a pair of periods. */
      overTime: params.get("view") === "bridge",
      get: (name: string) => params.get(name) ?? undefined,
      patch,
    };
  }, [params, patch]);
}

export type UrlState = ReturnType<typeof useUrlState>;
