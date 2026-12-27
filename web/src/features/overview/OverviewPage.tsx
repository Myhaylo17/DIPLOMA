import { ArrowRight } from "lucide-react";
import { Link } from "react-router-dom";
import { useDecompositionQuery, useOverviewQuery } from "@/api/queries";
import type { OverviewResponse } from "@/api/types";
import { DriversSummary } from "@/features/decomposition/DriversPanel";
import { Notices } from "@/components/Notices";
import { Num } from "@/components/Num";
import { Panel } from "@/components/Panel";
import { EmptyState, QueryState } from "@/components/QueryState";
import { Tray } from "@/components/Tray";
import { period, relativeChange } from "@/lib/format";
import { PageActions } from "@/shell/PageActions";
import { PAGES } from "@/shell/pages";
import { metricDirection, metricLabel, segmentLabel, useApp } from "@/state/appContext";
import { encodeSegment } from "@/state/urlState";
import { ExecutiveReportButton } from "@/features/report/ExecutiveReportButton";
import { KpiCard } from "./KpiCard";
import { MatrixChart } from "./MatrixChart";
import { SegmentTable } from "./SegmentTable";
import { TrendPanel } from "./TrendPanel";

const VERB = { up: "rose by", down: "fell by", flat: "did not change:" } as const;

function Headline({ data }: { data: OverviewResponse }) {
  const { meta, scope } = useApp();
  const { headline } = data;
  const drop = headline.top_drop;
  const direction = metricDirection(meta, headline.metric_id);
  const base = data.kpis.find((k) => k.id === headline.metric_id)?.base?.value ?? null;

  // The segment is marked, not filtered: alone it would have no mix effect, and the page would
  // contradict the sentence above the link.
  const search = new URLSearchParams({
    ...scope,
    ...(drop ? { segment: encodeSegment(drop.segment) } : {}),
  });

  return (
    <section
      aria-label="Summary"
      className="flex flex-wrap items-center justify-between gap-x-8 gap-y-3 border-l-4 border-accent pl-4"
    >
      <div className="max-w-4xl space-y-1">
        <p className="font-display text-[1.625rem] leading-snug font-semibold text-balance">
          {data.metric_label} {VERB[headline.direction]}{" "}
          <Num
            num={headline.change}
            unit="money"
            compact
            direction={direction}
            label={`Change of ${data.metric_label}`}
          />
          {headline.change_pct && " "}
          {headline.change_pct && (
            <span className="whitespace-nowrap text-ink-muted">
              (
              <Num
                num={headline.change_pct}
                text={relativeChange(headline.change_pct.value, base)}
                label={`Relative change of ${data.metric_label}`}
              />
              )
            </span>
          )}{" "}
          in {period(data.comparison.start, data.comparison.end)} against{" "}
          {period(data.base.start, data.base.end)}.
        </p>
        <p className="text-ink-muted">
          {drop ? (
            <>
              Largest drop:{" "}
              <span className="font-medium text-ink">{segmentLabel(meta, drop.segment)}</span>{" "}
              <Num num={drop.change} unit="money" direction={direction} label="Largest drop" />,
              mostly {drop.factor_label}{" "}
              <Num
                num={drop.factor_effect}
                unit="money"
                direction="neutral"
                label={`${drop.factor_label} effect`}
              />
              .
            </>
          ) : (
            "No segment fell in this selection."
          )}
        </p>
      </div>
      {drop && (
        <Link
          to={{ pathname: PAGES.tree.path, search: search.toString() }}
          data-print="hide"
          className="inline-flex h-9 items-center gap-1.5 rounded bg-accent px-3.5 font-medium text-white hover:bg-accent-hover"
        >
          Jump to Top Drop <ArrowRight aria-hidden className="size-4" />
        </Link>
      )}
    </section>
  );
}

export function OverviewPage() {
  const { meta, scope } = useApp();
  const overview = useOverviewQuery(scope);
  const decomposition = useDecompositionQuery(scope);
  const axes = meta.matrix_axes;

  return (
    <QueryState
      query={overview}
      height={640}
      empty={(d) =>
        // Sums over no rows are 0, not empty, so the API says it in a notice.
        (d.notices.some((n) => n.code === "no_data") ||
          d.kpis.every((k) => k.comparison === null)) && (
          <EmptyState title="No data in this selection">
            Choose another period or remove a filter.
          </EmptyState>
        )
      }
    >
      {(data) => (
        <div className="space-y-5">
          <PageActions>
            <ExecutiveReportButton />
          </PageActions>
          <Headline data={data} />
          <Panel
            title="What changed"
            hint="The two factors with the largest effect. An accounting split, not a proof of cause."
            actions={
              <Link
                to={{
                  pathname: PAGES.tree.path,
                  search: new URLSearchParams({ ...scope }).toString(),
                }}
                data-print="hide"
                className="text-sm font-medium text-accent hover:underline"
              >
                See all change drivers
              </Link>
            }
          >
            <QueryState query={decomposition} height={56}>
              {(d) => <DriversSummary data={d} />}
            </QueryState>
          </Panel>
          <Tray className="sm:grid-cols-2 xl:grid-cols-4">
            {data.kpis.map((kpi) => (
              <KpiCard key={kpi.id} kpi={kpi} />
            ))}
          </Tray>
          <div className="grid gap-4 xl:grid-cols-2">
            <TrendPanel data={data} />
            {data.matrix && (
              <Panel
                title={`${metricLabel(meta, data.matrix.x_kpi)} vs ${metricLabel(meta, data.matrix.y_kpi)}`}
                hint={`One bubble per segment; area is its share of ${metricLabel(meta, axes?.size ?? data.matrix.size_kpi)}. ${
                  data.matrix.x_threshold
                    ? "Dashed lines are the medians of the shown segments."
                    : "One segment has nothing to be compared with, so it gets no quadrant."
                }`}
              >
                <MatrixChart matrix={data.matrix} />
              </Panel>
            )}
          </div>
          <Panel
            title="Segments"
            hint="Change of the selected metric next to the position of each segment in the matrix."
          >
            <QueryState query={decomposition} height={300}>
              {(d) => <SegmentTable decomposition={d} matrix={data.matrix} />}
            </QueryState>
          </Panel>
          <Notices notices={data.notices} />
        </div>
      )}
    </QueryState>
  );
}
