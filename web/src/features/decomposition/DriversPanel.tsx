import { SlidersHorizontal } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import type {
  DecompositionResponse,
  Driver,
  DriverGroup,
  MetaSchema,
  Num as NumValue,
} from "@/api/types";
import { ChartTable } from "@/components/ChartTable";
import type { Column } from "@/components/DataTable";
import { Num } from "@/components/Num";
import { Panel } from "@/components/Panel";
import { Button } from "@/components/ui/button";
import type { CellFormat } from "@/lib/excel";
import { addMonths, month } from "@/lib/format";
import { isAvailable, PAGES } from "@/shell/pages";
import {
  dimensionLabel,
  isStructureFactor,
  metricDirection,
  useApp,
  valueLabel,
  valueWithId,
} from "@/state/appContext";
import { encodeFilters, type Periods } from "@/state/urlState";

/** Factors shown before "Show all". */
const FIRST = 3;

/** The verdict of a factor's effect: none for a structure (mix) factor. */
const directionOf = (meta: MetaSchema, metric: string, driver: Driver) =>
  isStructureFactor(meta, driver.id) ? "neutral" : metricDirection(meta, metric);

/** The same months a year earlier as P0, for a pair of adjacent months that the data allow. */
export function yearEarlier(meta: MetaSchema, p: Periods): Periods | null {
  const adjacent =
    addMonths(p.period_from, 1) === p.period_to &&
    p.base_to === p.period_from &&
    addMonths(p.base_from, 1) === p.base_to;
  const base_from = addMonths(p.period_from, -12);
  if (!adjacent || base_from < meta.data_span.first_month) return null;
  return { ...p, base_from, base_to: addMonths(base_from, 1) };
}

function Group({
  group: g,
  driver,
  unit,
  direction,
}: {
  group: DriverGroup;
  driver: Driver;
  unit: string;
  direction: ReturnType<typeof directionOf>;
}) {
  const { meta, url } = useApp();
  const offsets = g.rises.value > 0 && g.falls.value < 0;
  const name = `${driver.label}, ${g.label}`;
  return (
    <div className="min-w-0">
      <p className="text-xs font-medium text-ink-muted">By {g.label}</p>
      <ul className="mt-1 space-y-1" aria-label={`${driver.label} by ${g.label}`}>
        {g.values.map((v) => {
          const text = valueLabel(meta, g.dimension, v.value);
          return (
            <li key={v.value} className="grid grid-cols-[1fr_auto_3.25rem] items-center gap-x-3">
              <span className="relative min-w-0 px-1.5 py-0.5">
                <span
                  aria-hidden
                  className="absolute inset-y-0 left-0 rounded-xs bg-accent-tint"
                  style={{ width: `${(v.share.value * 100).toFixed(1)}%` }}
                />
                <button
                  type="button"
                  aria-label={`Filter by ${g.label}: ${text}`}
                  className="relative rounded-xs text-left font-medium text-accent hover:underline"
                  onClick={() => {
                    url.patch({
                      filters: encodeFilters({ ...url.filters, [g.dimension]: [v.value] }),
                    });
                  }}
                >
                  {text}
                </button>
              </span>
              <Num
                num={v.effect}
                unit={unit}
                compact
                direction={direction}
                label={`${name} ${text}`}
              />
              <Num
                num={v.share}
                unit="share"
                digits={0}
                className="text-right text-xs text-ink-muted"
                label={`${name} ${text}, share of the gross movement`}
              />
            </li>
          );
        })}
      </ul>
      {(g.other ?? offsets) && (
        <p className="mt-1.5 flex flex-wrap gap-x-3 px-1.5 text-xs text-ink-muted">
          {g.other && (
            <span>
              Others, net{" "}
              <Num
                num={g.other}
                unit={unit}
                compact
                direction="neutral"
                label={`${name}, others`}
              />
            </span>
          )}
          {offsets && (
            <span>
              Rises{" "}
              <Num num={g.rises} unit={unit} compact direction="neutral" label={`${name}, rises`} />{" "}
              offset by falls{" "}
              <Num num={g.falls} unit={unit} compact direction="neutral" label={`${name}, falls`} />
            </span>
          )}
        </p>
      )}
    </div>
  );
}

interface DriverRow {
  driver: Driver;
  group: DriverGroup | null;
  /** `null`: the values that are not listed, or a factor without a ranking. */
  value: string | null;
  effect: NumValue;
  share: NumValue | null;
}

/** One line per listed value; the lines of a group add up to its factor. */
export function driverRows(drivers: Driver[]): DriverRow[] {
  return drivers.flatMap((driver): DriverRow[] =>
    driver.groups.length === 0
      ? [{ driver, group: null, value: null, effect: driver.effect, share: null }]
      : driver.groups.flatMap((group) => [
          ...group.values.map((v) => ({ driver, group, ...v })),
          ...(group.other
            ? [{ driver, group, value: null, effect: group.other, share: null }]
            : []),
        ]),
  );
}

/** Which factor moved the metric most, and in which part of the business. */
export function DriversPanel({ data }: { data: DecompositionResponse }) {
  const { meta, url, periods } = useApp();
  const [all, setAll] = useState(false);
  const { drivers, unit } = data;
  const shown = all ? drivers : drivers.filter((d, i) => i < FIRST || d.kind === "entry_exit");
  const earlier = yearEarlier(meta, periods);
  const whatIf = new URLSearchParams({
    ...(url.profile ? { profile: url.profile } : {}),
    ...(url.filtersText ? { filters: url.filtersText } : {}),
  });

  const where = (r: DriverRow) => (r.group ? dimensionLabel(meta, r.group.dimension) : "All");
  const what = (r: DriverRow) =>
    r.group && r.value !== null
      ? valueWithId(meta, r.group.dimension, r.value)
      : r.group
        ? "Others"
        : "All";
  const columns: Column<DriverRow>[] = [
    {
      id: "driver",
      header: "Factor",
      sort: (r) => r.driver.label,
      render: (r) => r.driver.label,
    },
    { id: "dimension", header: "Broken down by", sort: where, render: where },
    { id: "value", header: "Value", sort: what, render: what },
    {
      id: "effect",
      header: "Effect",
      align: "right",
      sort: (r) => r.effect.value,
      format: unit as CellFormat,
      render: (r) => (
        <Num
          num={r.effect}
          unit={unit}
          digits={0}
          direction={directionOf(meta, data.metric_id, r.driver)}
        />
      ),
    },
    {
      id: "share",
      header: "Share of the gross movement",
      align: "right",
      sort: (r) => r.share?.value ?? null,
      format: "share",
      render: (r) => <Num num={r.share} unit="share" />,
    },
  ];

  return (
    <Panel
      title="What changed"
      hint="Factors by the size of their effect, and the values that contributed most. An accounting split, not a proof of cause. Pick a value to filter by it."
      actions={
        <>
          {earlier && (
            <Button
              onClick={() => {
                url.patch({ ...earlier });
              }}
            >
              Compare with {month(earlier.base_from)}
            </Button>
          )}
          {isAvailable(PAGES.whatif, meta) && (
            <Link
              to={{ pathname: PAGES.whatif.path, search: whatIf.toString() }}
              data-print="hide"
              className="inline-flex h-8 items-center gap-1.5 rounded border border-line-strong/60 bg-surface px-2.5 text-sm font-medium whitespace-nowrap text-ink hover:bg-accent-tint"
            >
              <SlidersHorizontal aria-hidden className="size-4" /> Simulate this selection
            </Link>
          )}
        </>
      }
    >
      {drivers.length === 0 ? (
        <p className="text-ink-muted">No factor moved between the periods.</p>
      ) : (
        <>
          <ol className="grid gap-x-8 gap-y-5 lg:grid-cols-3">
            {shown.map((driver) => {
              const direction = directionOf(meta, data.metric_id, driver);
              return (
                <li key={driver.id} className="min-w-0 space-y-2.5 border-t-2 border-line pt-2">
                  <h3 className="flex items-baseline justify-between gap-3 font-display font-semibold">
                    {driver.label}
                    <Num
                      num={driver.effect}
                      unit={unit}
                      compact
                      direction={direction}
                      label={`${driver.label} effect`}
                    />
                  </h3>
                  {driver.shared && data.segments.length > 1 && (
                    <p className="text-sm text-ink-muted">
                      One value for the whole selection. Filter by a value to see how it changed
                      there.
                    </p>
                  )}
                  {driver.groups.map((g) => (
                    <Group
                      key={g.dimension}
                      group={g}
                      driver={driver}
                      unit={unit}
                      direction={direction}
                    />
                  ))}
                </li>
              );
            })}
          </ol>
          {(all || shown.length < drivers.length) && (
            <Button
              className="mt-4"
              aria-expanded={all}
              onClick={() => {
                setAll(!all);
              }}
            >
              {all ? "Show the largest only" : `Show all ${drivers.length} factors`}
            </Button>
          )}
          <ChartTable
            columns={columns}
            rows={driverRows(drivers)}
            rowKey={(r) => JSON.stringify([r.driver.id, r.group?.dimension, r.value])}
            caption={`Change drivers of ${data.metric_label}`}
            exportName="change-drivers"
          />
        </>
      )}
    </Panel>
  );
}

/** The two largest factors in a line each, for the first page. */
export function DriversSummary({ data }: { data: DecompositionResponse }) {
  const { meta } = useApp();
  const top = data.drivers.slice(0, 2);
  if (top.length === 0) {
    return <p className="text-ink-muted">No factor moved between the periods.</p>;
  }
  return (
    <ul className="space-y-1.5">
      {top.map((driver) => {
        const direction = directionOf(meta, data.metric_id, driver);
        return (
          <li key={driver.id}>
            <span className="font-medium">{driver.label}</span>{" "}
            <Num
              num={driver.effect}
              unit={data.unit}
              compact
              direction={direction}
              label={`${driver.label} effect`}
            />
            {driver.shared && data.segments.length > 1 && (
              <span className="text-ink-muted">. One value for the whole selection</span>
            )}
            {driver.groups.length > 0 && (
              <span className="text-ink-muted">
                . Largest contribution:{" "}
                {driver.groups.map((g, i) => {
                  const [first] = g.values;
                  return (
                    first && (
                      <span key={g.dimension}>
                        {i > 0 && "; "}
                        {g.label}{" "}
                        <span className="text-ink">
                          {valueLabel(meta, g.dimension, first.value)}
                        </span>{" "}
                        <Num
                          num={first.effect}
                          unit={data.unit}
                          compact
                          direction={direction}
                          label={`${driver.label}, ${g.label}, largest contribution`}
                        />
                      </span>
                    )
                  );
                })}
              </span>
            )}
          </li>
        );
      })}
    </ul>
  );
}
