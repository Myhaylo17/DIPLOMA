import { useLocation } from "react-router-dom";
import { BUSINESS_TZ } from "@/api/contract";
import { useHealthQuery } from "@/api/queries";
import type { MetaSchema } from "@/api/types";
import { useAnswer } from "@/components/QueryState";
import type { Report } from "@/lib/excel";
import { period, timestamp } from "@/lib/format";
import { dimensionLabel, metricLabel, useApp, valueWithId } from "@/state/appContext";
import type { Filters } from "@/state/urlState";
import { pageAt } from "./pages";

export interface ReportScope {
  /** Lines that only this table knows, such as the audited period or the levers. */
  facts?: Report["facts"];
  /** A run stored earlier: the filters and periods on screen say nothing about it. */
  stored?: boolean;
  /** The range of the table, where it is not the pair of periods in the link. */
  range?: string;
  /** Filters of the answer, where they are not the ones in the link. */
  filters?: Filters;
}

export function filterText(meta: MetaSchema, filters: Filters | null): string {
  const parts = Object.entries(filters ?? {}).map(
    ([dim, values]) =>
      `${dimensionLabel(meta, dim)}: ${values.map((v) => valueWithId(meta, dim, v)).join(", ")}`,
  );
  return parts.length > 0 ? parts.join("; ") : "None (all segments)";
}

const slug = (text: string) =>
  text
    .toLowerCase()
    .replace(/[^a-z0-9]+/gu, "-")
    .replace(/^-+|-+$/gu, "");

/** The day in the business time zone as `YYYY-MM-DD`. */
const today = (now: Date) =>
  new Intl.DateTimeFormat("sv-SE", { timeZone: BUSINESS_TZ }).format(now);

/** Heading and origin of an Excel report of the current page. */
export function useReport() {
  const { meta, url, metricId, periods } = useApp();
  const page = pageAt(useLocation().pathname);
  const { dataVersion } = useAnswer();
  const health = useHealthQuery(url.profile).data;
  const version = dataVersion ?? meta.data_version;
  // The run is known for one version only; after a new load it must not be named for old numbers.
  const run = health?.data_version === version ? health.data["run_id"] : undefined;

  return (
    title: string,
    name: string,
    { facts = [], stored = false, filters, range }: ReportScope = {},
  ): Omit<Report, "columns" | "rows"> => {
    const now = new Date();
    const has = (filter: (typeof page.filters)[number]) => !stored && page.filters.includes(filter);
    const p = periods;
    return {
      title,
      sheetName: page.label,
      fileName: `${slug(page.label)}_${slug(name)}_${today(now)}.xlsx`,
      facts: [
        [
          "Report",
          stored
            ? page.label
            : `${page.label} · ${meta.profile.label} · ${meta.profile.data_label}`,
        ],
        ...(range ? ([["Period", range]] as Report["facts"]) : []),
        ...(has("period") && !range
          ? ([
              [
                "Period",
                `P0 ${period(p.base_from, p.base_to)} → P1 ${period(p.period_from, p.period_to)}`,
              ],
            ] as Report["facts"])
          : []),
        ...(has("metric") ? ([["Metric", metricLabel(meta, metricId)]] as Report["facts"]) : []),
        ...(has("dimensions")
          ? ([["Filters", filterText(meta, filters ?? url.filters)]] as Report["facts"])
          : []),
        ...facts,
        ...(stored
          ? []
          : ([["Data version", run ? `${version} · run ${run}` : version]] as Report["facts"])),
        ["Exported", timestamp(now.toISOString())],
      ],
    };
  };
}
