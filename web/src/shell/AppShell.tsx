import { Tooltip } from "radix-ui";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, Outlet, useLocation } from "react-router-dom";
import { useUser } from "@/api/auth";
import { hasCode } from "@/api/client";
import { isOwnProfile } from "@/api/ownData";
import { useHealthQuery, useMetaQuery } from "@/api/queries";
import { Badge } from "@/components/Badge";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { ErrorState, LoadingState } from "@/components/QueryState";
import { ExplainProvider } from "@/explain/ExplainDrawer";
import { SignedOutScreen } from "@/features/auth/SignedOutScreen";
import { date, setCurrency } from "@/lib/format";
import { AppContext, type AppContextValue } from "@/state/appContext";
import { defaultPeriods, useUrlState } from "@/state/urlState";
import { CapabilityGate } from "./CapabilityGate";
import { DataUpdated } from "./DataUpdated";
import { FilterBar } from "./FilterBar";
import { LeftOutMonths } from "./LeftOutMonths";
import { PageActionsSlot } from "./PageActions";
import { isAvailable, pageAt, type PageDef } from "./pages";
import { PrintScope } from "./PrintScope";
import { Sidebar } from "./Sidebar";

const APP_TITLE = "KPI Tree & What-If Simulator";

/**
 * Names the page in the browser tab, and after a move to another page puts the focus on its
 * heading: without it a screen reader says nothing and the keyboard stays in the menu.
 */
function usePageChange(page: PageDef) {
  const heading = useRef<HTMLHeadingElement>(null);
  const last = useRef(page.path);
  useEffect(() => {
    document.title = `${page.label} · ${APP_TITLE}`;
    if (last.current === page.path) return;
    last.current = page.path;
    heading.current?.focus({ preventScroll: true });
  }, [page]);
  return heading;
}

function PageHeader({
  page,
  evidence,
  actions,
}: {
  page: PageDef;
  evidence: Record<string, string>;
  /** Receives the element that `PageActions` of the page are drawn into. */
  actions: (slot: HTMLElement | null) => void;
}) {
  const heading = usePageChange(page);
  return (
    <header className="mb-5">
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
        <div className="min-w-0">
          <h1
            ref={heading}
            tabIndex={-1}
            className="font-display text-lg font-semibold focus:outline-none"
          >
            {page.label}
          </h1>
          <p className="text-ink-muted">
            <span className="sr-only">What this screen shows: </span>
            {page.shows}
          </p>
        </div>
        <div ref={actions} className="empty:hidden" />
      </div>
      {page.zone === "audit" && (
        <dl className="mt-3 flex flex-wrap gap-x-6 gap-y-1 border-y border-line py-2 font-mono text-xs">
          {Object.entries(evidence).map(([label, value]) => (
            <div key={label} className="flex gap-2">
              <dt className="text-ink-muted">{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      )}
      <PrintScope page={page} />
    </header>
  );
}

export function AppShell() {
  const url = useUrlState();
  const { pathname } = useLocation();
  const [slot, setSlot] = useState<HTMLElement | null>(null);
  const page = pageAt(pathname);
  const metaQuery = useMetaQuery(url.profile);
  const health = useHealthQuery(url.profile);
  const meta = metaQuery.data;
  // A profile without published data knows nothing, not even its neighbours: ask the default one.
  const lost = metaQuery.isError && url.profile !== undefined;
  const fallback = useMetaQuery(undefined, lost).data;
  // A guest gets the same refusal for an own workspace after the session ended as for a stranger's.
  const user = useUser();
  const refused = isOwnProfile(url.profile) && hasCode(metaQuery.error, "unknown_profile");

  const app = useMemo<AppContextValue | null>(() => {
    if (!meta) return null;
    // Before the children below are drawn: every money number reads it.
    setCurrency(meta.currency.symbol);
    const metricId = url.metricId ?? meta.default_metric;
    const periods = url.periods ?? defaultPeriods(meta);
    return {
      meta,
      url,
      metricId,
      periods,
      scope: {
        ...periods,
        metric_id: metricId,
        ...(url.filtersText ? { filters: url.filtersText } : {}),
        ...(url.profile ? { profile: url.profile } : {}),
      },
    };
  }, [meta, url]);

  const evidence: Record<string, string> = {};
  if (health.data) {
    const { data, data_label } = health.data;
    evidence["data"] = data_label;
    if (data["run_id"]) evidence["run"] = data["run_id"];
    if (data["as_of"]) evidence["as of"] = date(data["as_of"]);
  }

  return (
    <div className="flex min-h-screen">
      <a
        href="#main"
        className="absolute left-2 z-50 -translate-y-20 rounded bg-surface px-3 py-2 focus:translate-y-2"
      >
        Skip to content
      </a>
      <div className="bg-nav print:hidden">
        <Sidebar meta={meta} profiles={(meta ?? fallback)?.profiles ?? []} url={url} />
      </div>
      <div className="min-w-0 flex-1">
        {refused && user === null ? (
          <main id="main" className="p-6">
            <h1 className="sr-only">{page.label}</h1>
            <SignedOutScreen other={fallback?.profile.label} />
          </main>
        ) : metaQuery.isError && !(refused && user === undefined) ? (
          <main id="main" className="p-6">
            <h1 className="sr-only">{page.label}</h1>
            <ErrorState error={metaQuery.error} onRetry={() => void metaQuery.refetch()} />
            {lost && fallback && (
              <p className="mt-4">
                <Link to={{ pathname }} className="font-medium text-accent hover:underline">
                  Open {fallback.profile.label}
                </Link>
              </p>
            )}
          </main>
        ) : !app ? (
          <main id="main" className="p-6">
            <h1 className="sr-only">{page.label}</h1>
            <LoadingState height={480} />
          </main>
        ) : (
          // Another profile is another application: nothing of the previous one stays on screen.
          <AppContext key={app.meta.profile.id} value={app}>
            <Tooltip.Provider delayDuration={150}>
              <ExplainProvider>
                <FilterBar page={page} />
                <DataUpdated version={app.meta.data_version} />
                <main id="main" className="mx-auto max-w-[1680px] px-6 py-5">
                  <PageHeader page={page} evidence={evidence} actions={setSlot} />
                  <LeftOutMonths meta={app.meta} />
                  <PageActionsSlot value={slot}>
                    <ErrorBoundary resetKey={page.path}>
                      {isAvailable(page, meta) ? <Outlet /> : <CapabilityGate page={page} />}
                    </ErrorBoundary>
                  </PageActionsSlot>
                  <footer className="mt-6 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-muted">
                    <Badge>{app.meta.profile.data_label}</Badge>
                    <span>Click a number to see its formula, SQL and lineage.</span>
                    <span className="ml-auto font-mono break-all">
                      Data version {app.meta.data_version}
                    </span>
                  </footer>
                </main>
              </ExplainProvider>
            </Tooltip.Provider>
          </AppContext>
        )}
      </div>
    </div>
  );
}
