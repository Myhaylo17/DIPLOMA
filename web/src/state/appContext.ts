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
