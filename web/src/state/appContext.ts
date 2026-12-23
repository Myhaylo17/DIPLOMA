import { createContext, useContext } from "react";
import type { MetaSchema } from "@/api/types";
import type { Periods, UrlState } from "./urlState";

/** What every page needs: the active profile's schema and the resolved global filters. */
export interface AppContextValue {
  meta: MetaSchema;
  url: UrlState;
  metricId: string;
  /** Periods from the link, or the default pair. */
  periods: Periods;
  /** Query parameters shared by `/overview`, `/decomposition` and `/decomposition/compare`. */
  scope: Periods & { metric_id: string; filters?: string; profile?: string };
}

export const AppContext = createContext<AppContextValue | null>(null);

export function useApp(): AppContextValue {
  const value = useContext(AppContext);
  if (!value) throw new Error("useApp must be used inside AppShell");
  return value;
}

export function metricLabel(meta: MetaSchema, id: string): string {
  return (
    meta.metrics.find((m) => m.id === id)?.label ?? meta.kpis.find((k) => k.id === id)?.label ?? id
  );
}

export function dimensionLabel(meta: MetaSchema, id: string): string {
  return meta.dimensions.find((d) => d.id === id)?.label ?? id;
}

/**
 * Whether a rise of a metric is good news: from the KPI list when it is there, otherwise from the
 * sign it has in a composite metric (a subtracted term is a cost).
 */
export function metricDirection(meta: MetaSchema, id: string): "good-up" | "good-down" | "neutral" {
  const kpi = meta.kpis.find((k) => k.id === id);
  if (kpi) return kpi.higher_is_better ? "good-up" : "good-down";
  const term = meta.metrics.flatMap((m) => m.terms).find((t) => t.metric === id);
  if (term) return term.sign > 0 ? "good-up" : "good-down";
  return "neutral";
}

/**
 * A structure (mix) factor is a segment's share of a total: `x / Σ x`. Its sign depends on the
 * segment and the base level, so it is shown without a verdict (KB §4.2).
 */
export function isStructureFactor(meta: MetaSchema, id: string): boolean {
  const formula = meta.factors.find((f) => f.id === id)?.formula ?? "";
  return /= (\w+) \/ Σ \1$/u.test(formula);
}
