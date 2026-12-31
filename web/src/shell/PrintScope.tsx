import type { MetaSchema } from "@/api/types";
import { date, period } from "@/lib/format";
import { metricLabel, useApp } from "@/state/appContext";
import { defaultBridgeRange } from "@/state/urlState";
import { PAGES, type PageDef } from "./pages";
import { filterText, pairText } from "./useReport";

const span = ({ data_span: s }: MetaSchema) =>
  s.first_day && s.last_day
    ? `${date(s.first_day)} – ${date(s.last_day)}`
    : period(s.first_month, s.months_end);

/**
 * What the figures on paper are about. The filter bar is not printed, so without these lines a
 * sheet does not say which period and which segments it shows. Nothing of it is on screen.
 */
export function PrintScope({ page }: { page: PageDef }) {
  const { meta, url, metricId, periods } = useApp();
  const has = (kind: PageDef["filters"][number]) => page.filters.includes(kind);
  const lastMonths = defaultBridgeRange(meta);
  const facts: [string, string][] = [
    ["Data set", `${meta.profile.label} · ${meta.profile.data_label}`],
  ];
  if (has("period")) {
    const range = url.bridgeRange ?? lastMonths;
    facts.push([
      "Period",
      page.path === PAGES.tree.path && url.overTime
        ? period(range.period_from, range.period_to)
        : pairText(periods),
    ]);
  } else if (has("auditPeriod")) {
    // The API audits the last months when the link names no dates.
    const audited = url.auditPeriod ?? lastMonths;
    facts.push(["Period", period(audited.period_from, audited.period_to)]);
  } else {
    facts.push(["Data from", span(meta)]);
  }
  if (has("metric")) facts.push(["Metric", metricLabel(meta, metricId)]);
  if (has("dimensions")) {
    facts.push([
      "Filters",
      url.filters === null ? "Not readable in this link" : filterText(meta, url.filters),
    ]);
  }
  return (
    <dl
      data-testid="print-scope"
      className="mt-3 hidden grid-cols-[auto_1fr] gap-x-4 gap-y-0.5 border-y border-line py-2 text-sm print:grid"
    >
      {facts.map(([name, value]) => (
        <div key={name} className="contents">
          <dt className="text-ink-muted">{name}</dt>
          <dd className="wrap-anywhere">{value}</dd>
        </div>
      ))}
    </dl>
  );
}
