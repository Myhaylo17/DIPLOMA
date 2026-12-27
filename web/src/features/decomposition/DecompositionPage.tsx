import { useCallback, useMemo, useState } from "react";
import { useDecompositionQuery } from "@/api/queries";
import type { DecompositionQuery, DecompositionResponse, Num as NumValue } from "@/api/types";
import { Chart, type ChartProps } from "@/components/chart/Chart";
import { Notices } from "@/components/Notices";
import { Num } from "@/components/Num";
import { Panel } from "@/components/Panel";
import { EmptyState, ErrorState, QueryState } from "@/components/QueryState";
import type { Tone } from "@/components/chart/waterfall";
import { Segmented } from "@/components/Segmented";
import { byUnit, period } from "@/lib/format";
import { cn } from "@/lib/utils";
import { isStructureFactor, metricDirection, segmentLabel, useApp } from "@/state/appContext";
import { parseSegment } from "@/state/urlState";
import { BreakdownTable } from "./BreakdownTable";
import { BridgeView } from "./BridgeView";
import { ConcentrationView } from "./ConcentrationView";
import { DriversPanel } from "./DriversPanel";
import { createHighlight, type HighlightStore, useHighlight } from "./highlight";
import { KpiTree } from "./KpiTree";
import {
  hasEntryExit,
  isExact,
  residualText,
  waterfallBars,
  waterfallHeight,
  waterfallOption,
} from "./waterfall";

/** A metric made of other metrics: its tree has three levels. */
const isComposite = (d: DecompositionResponse) =>
  d.tree.some((n) => n.kind === "metric" && n.parent !== null);

/** `P0 + effects = P1` as the closing line of a ledger, with the residual under a double rule. */
function BalanceLine({ data }: { data: DecompositionResponse }) {
  const { meta } = useApp();
  const exact = isExact(data);
  const figure = (
    caption: string,
    num: NumValue,
    options: { change?: boolean; rule?: boolean },
  ) => (
    <div>
      <p className="font-sans text-xs text-ink-muted">{caption}</p>
      <Num
        num={num}
        unit={data.unit}
        compact
        label={caption}
        className={cn("text-lg font-semibold", options.rule && "reconciled")}
        {...(options.change ? { direction: metricDirection(meta, data.metric_id) } : {})}
      />
    </div>
  );
  return (
    <section
      aria-label="Reconciliation"
      className="flex flex-wrap items-end gap-x-5 gap-y-3 border-l-4 border-accent pl-4 font-display"
    >
      {figure(`P0 · ${period(data.base.start, data.base.end)}`, data.base_value, {})}
      <span aria-hidden className="pb-0.5 text-lg text-ink-muted">
        +
      </span>
      {figure("Sum of the effects", data.change, { change: true })}
      <span aria-hidden className="pb-0.5 text-lg text-ink-muted">
        =
      </span>
      {figure(`P1 · ${period(data.comparison.start, data.comparison.end)}`, data.comparison_value, {
        rule: exact,
      })}
      <div
        data-testid="residual"
        className={cn(
          "ml-2 rounded border px-2.5 py-1 text-sm font-semibold",
          exact
            ? "border-positive/40 bg-positive-tint text-positive"
            : "border-warning/40 bg-warning-tint text-warning",
        )}
      >
        Residual: <Num num={data.residual} text={residualText(data)} label="Residual" />
      </div>
    </section>
  );
}

/** The waterfall with the bar of the highlighted factor; a hover draws this chart again and no more. */
function LinkedWaterfall({
  data,
  highlight,
  ...chart
}: Pick<ChartProps, "option" | "height" | "label"> & {
  data: DecompositionResponse;
  highlight: HighlightStore;
}) {
  const bars = useMemo(() => waterfallBars(data), [data]);
  const at = useHighlight(highlight, (factor) => bars.findIndex((b) => b.id === factor));
  return (
    <Chart
      {...chart}
      highlight={at}
      onHover={(event) => {
        const mark = event?.data as { stepId?: unknown } | undefined;
        const step = data.steps.find((s) => s.id === mark?.stepId && s.kind === "factor");
        highlight.set(step?.id ?? null);
      }}
    />
  );
}

/** The change between two periods: ledger, drivers, tree, waterfall and segments. */
function PairView() {
  const { meta, scope, url } = useApp();
  const standard = meta.zero_modes[0]?.id;
  const zeroMode = url.zeroMode ?? standard;
  const mode = meta.zero_modes.find((m) => m.id === zeroMode);
  const query = useDecompositionQuery({
    ...scope,
    ...(zeroMode ? { zero_mode: zeroMode as NonNullable<DecompositionQuery["zero_mode"]> } : {}),
  });
  const [highlight] = useState(createHighlight);

  const data = query.data;
  const tone = useCallback(
    (id: string, value: number): Tone => {
      const direction = metricDirection(meta, data?.metric_id ?? "");
      // A float error of a hryvnia's fraction is neither good nor bad.
      const nothing = Math.abs(value) < 0.005;
      if (nothing || direction === "neutral" || isStructureFactor(meta, id)) return "neutral";
      return value > 0 === (direction === "good-up") ? "positive" : "negative";
    },
    [meta, data?.metric_id],
  );
  const option = useMemo(
    () =>
      data ? waterfallOption(data, { tone, segmentLabel: (key) => segmentLabel(meta, key) }) : null,
    [data, meta, tone],
  );

  const zeroSwitch = zeroMode && (
    <Segmented
      label="Treatment of zero segments"
      value={zeroMode}
      options={meta.zero_modes.map((m) => ({ value: m.id, label: m.label }))}
      onChange={(id) => {
        // The standard mode needs no parameter, so the link is back to what it was.
        url.patch({ zero_mode: id === standard ? undefined : id });
      }}
    />
  );

  if (query.isError) {
    // The switch stays: a mode that fails must not be a dead end.
    return (
      <div className="space-y-4">
        {zeroSwitch}
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      </div>
    );
  }
  return (
    <QueryState
      query={query}
      height={640}
      empty={(d) =>
        d.segments.length === 0 && (
          <EmptyState title="No segments in this selection">
            Choose another period or remove a filter.
          </EmptyState>
        )
      }
    >
      {(d) => (
        <div className="space-y-5">
          <BalanceLine data={d} />
          <DriversPanel key={`${d.metric_id}:${url.filtersText ?? ""}`} data={d} />
          <div
            className={cn(
              "grid gap-4",
              // A tree of three levels needs more room than a tree of two.
              isComposite(d) ? "min-[1400px]:grid-cols-[3fr_2fr]" : "xl:grid-cols-2",
            )}
          >
            <Panel
              title="KPI tree"
              hint="What each node added to the change; a thicker line carries more of it. Point at a factor to find it in the waterfall."
              className="flex flex-col"
              bodyClassName="flex flex-1 flex-col p-0"
            >
              <KpiTree tone={tone} data={d} highlight={highlight} />
            </Panel>
            <Panel
              title="LMDI waterfall"
              hint="From P0 to P1 through every factor. The axis does not start at zero."
              actions={zeroSwitch}
            >
              {option && (
                <LinkedWaterfall
                  data={d}
                  highlight={highlight}
                  option={option}
                  height={waterfallHeight(d, isComposite(d))}
                  label={`Waterfall of ${d.metric_label} from ${byUnit(d.base_value.value, d.unit)} to ${byUnit(d.comparison_value.value, d.unit)}`}
                />
              )}
              {mode && (
                <p className="mt-2 text-xs text-ink-muted" data-testid="zero-mode-note">
                  <span className="font-medium text-ink">{mode.label}:</span> {mode.description}
                  {!hasEntryExit(d) &&
                    d.zero_mode === standard &&
                    " There is none here, so both options give the same bars."}
                </p>
              )}
              <p className="mt-2 text-xs text-ink-muted">
                Grey bars are structure (mix) effects. Their sign depends on the segment and the
                base level: read them per segment below, not as good or bad.
              </p>
            </Panel>
          </div>
          <Panel
            title="Contributions by segment"
            hint="Every column adds up to the level above. Open a value to see what is inside."
          >
            {/* Another filter has other segments: a path into the old ones would end nowhere. */}
            <BreakdownTable
              key={`${d.metric_id}:${url.filtersText ?? ""}:${url.get("segment") ?? ""}`}
              data={d}
              marked={parseSegment(url.get("segment"))}
              zeroModeLabel={mode?.label}
            />
          </Panel>
          <Notices notices={d.notices} />
        </div>
      )}
    </QueryState>
  );
}

const VIEWS = [
  { value: "pair", label: "Two periods" },
  { value: "bridge", label: "Over time" },
  { value: "concentration", label: "Concentration" },
];

export function DecompositionPage() {
  const { url } = useApp();
  const view = VIEWS.find((v) => v.value === url.get("view"))?.value ?? "pair";
  return (
    <div className="space-y-5">
      <Segmented
        label="View"
        value={view}
        options={VIEWS}
        onChange={(next) => {
          url.patch({ view: next === "pair" ? undefined : next });
        }}
      />
      {view === "bridge" && <BridgeView />}
      {view === "concentration" && <ConcentrationView />}
      {view === "pair" && <PairView />}
    </div>
  );
}
