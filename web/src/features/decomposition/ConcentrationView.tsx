import { ChevronRight, Filter, ZoomIn, ZoomOut } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useConcentrationQuery } from "@/api/queries";
import type {
  ConcentrationQuery,
  ConcentrationResponse,
  ConcentrationScope,
  MetaSchema,
} from "@/api/types";
import { Badge } from "@/components/Badge";
import { Chart } from "@/components/chart/Chart";
import { ChartTable } from "@/components/ChartTable";
import type { Column } from "@/components/DataTable";
import { Notices } from "@/components/Notices";
import { Num } from "@/components/Num";
import { Panel } from "@/components/Panel";
import { EmptyState, QueryState } from "@/components/QueryState";
import { Segmented } from "@/components/Segmented";
import { Select } from "@/components/Select";
import { Button } from "@/components/ui/button";
import type { CellFormat } from "@/lib/excel";
import { period, residual } from "@/lib/format";
import {
  dimensionLabel,
  metricDirection,
  segmentLabel,
  useApp,
  valueLabel,
} from "@/state/appContext";
import { encodeFilters } from "@/state/urlState";
import {
  buildTiles,
  dimensionOrders,
  effectTone,
  encodeFocus,
  FIGURE_HELP,
  findFocus,
  indexTiles,
  isExact,
  isRead,
  type NodeRow,
  nodeRows,
  parseDims,
  type Tile,
  tilePath,
  treemapOption,
  VERDICTS,
  visibleTiles,
  withPath,
} from "./concentration";
import { breakdownsOf, LENGTH_NOTICE, SharedBreakdown } from "./SharedBreakdown";

const toDirection = (tone: ReturnType<typeof effectTone>, direction: string) =>
  tone === "neutral" ? "neutral" : (direction as "good-up" | "good-down");

/** The verdict of one scope in a plain sentence; every figure of it opens its explanation. */
export function VerdictSentence({
  scope,
  segments,
  className,
}: {
  scope: ConcentrationScope;
  segments: ConcentrationResponse["segments"];
  className?: string;
}) {
  const n = <Num num={segments} unit="count" label="Segments" />;
  const k = <Num num={scope.top_count} unit="count" label="Segments in the top group" />;
  const carried = (
    <Num num={scope.top_share} unit="share" digits={0} label="Share of the movement" />
  );
  const held = <Num num={scope.top_size_share} unit="share" digits={0} label="Share of the size" />;
  const single = scope.top_count.value === 1;
  let text;
  switch (scope.verdict) {
    case "localized":
      text = (
        <>
          {k} of {n} segments {single ? "carries" : "carry"} {carried} of the movement and{" "}
          {single ? "holds" : "hold"} {held} of the size.
        </>
      );
      break;
    case "systemic":
      text = (
        <>
          No small group stands out:{" "}
          {single ? "the segment that moved most" : <>the {k} segments that moved most</>} of {n}{" "}
          {single ? "carries" : "carry"} {carried} of the movement and {single ? "holds" : "hold"}{" "}
          {held} of the size.
        </>
      );
      break;
    case "no_change":
      text =
        scope.id === "total" ? (
          <>Nothing moved between the two periods, so there is nothing to locate.</>
        ) : (
          <>This factor did not move, or only by rounding, so there is nothing to locate.</>
        );
      break;
    case "shared_factor":
      text = <>One value for the whole selection. Filter by a value to see how it changed there.</>;
      break;
    case "too_few_segments":
      text = (
        <>
          Segments here: {n}. That is too few to say whether the change is concentrated, because the
          largest one always carries about half.
        </>
      );
      break;
  }
  return <p className={className}>{text}</p>;
}

function Verdict({ scope }: { scope: ConcentrationScope }) {
  const { label, tone } = VERDICTS[scope.verdict];
  return (
    <Badge tone={tone} className="px-2.5 py-1 text-sm">
      {label}
    </Badge>
  );
}

/** What the verdict says and how the figures under it are read, in plain words. */
function Reading({ scope }: { scope: ConcentrationScope }) {
  return (
    <>
      <p className="mt-1 text-sm text-ink-muted" data-testid="verdict-meaning">
        {VERDICTS[scope.verdict].meaning}
      </p>
      <details className="mt-3 max-w-3xl text-sm">
        <summary className="w-fit cursor-pointer rounded-xs text-accent hover:underline">
          How to read these figures
        </summary>
        <dl className="mt-2 space-y-1.5">
          {FIGURE_HELP.map(([term, text]) => (
            <div key={term}>
              <dt className="inline font-medium">{term}: </dt>
              <dd className="inline text-ink-muted">{text}</dd>
            </div>
          ))}
        </dl>
      </details>
    </>
  );
}

function Figures({ scope, unit }: { scope: ConcentrationScope; unit: string }) {
  const items = [
    { name: "HHI of the movement", num: scope.hhi, digits: 3 },
    { name: "Lowest possible HHI, 1 / segments", num: scope.hhi_floor, digits: 3 },
    { name: "Effective number of segments", num: scope.effective, digits: 1 },
  ];
  return (
    <dl className="flex flex-wrap gap-x-8 gap-y-2">
      {items.map((i) => (
        <div key={i.name}>
          <dt className="text-xs text-ink-muted">{i.name}</dt>
          <dd className="text-base font-semibold">
            <Num num={i.num} digits={i.digits} label={i.name} />
          </dd>
        </div>
      ))}
      <div>
        <dt className="text-xs text-ink-muted">Gross movement</dt>
        <dd className="text-base font-semibold">
          <Num num={scope.gross} unit={unit} compact label="Gross movement" />
        </dd>
      </div>
    </dl>
  );
}

/** One factor per line: its verdict and the segments that carry it. */
function FactorVerdicts({
  data,
  onBreakdown,
}: {
  data: ConcentrationResponse;
  /** Shows what changed behind a factor that has no segment to name. */
  onBreakdown: (factor: string) => void;
}) {
  const factors = data.scopes.filter((s) => s.id !== "total");
  if (factors.length === 0) return null;
  return (
    <div className="mt-5 max-w-3xl overflow-x-auto">
      <table className="w-full border-t border-line text-sm">
        <caption className="sr-only">Where the movement of each factor sits</caption>
        <thead>
          <tr className="text-left text-xs text-ink-muted">
            <th scope="col" className="py-2 pr-3 font-medium">
              Factor
            </th>
            <th scope="col" className="px-3 py-2 font-medium">
              Verdict
            </th>
            <th scope="col" className="px-3 py-2 text-right font-medium">
              Top segments
            </th>
            <th scope="col" className="px-3 py-2 text-right font-medium">
              Of the movement
            </th>
            <th scope="col" className="py-2 pl-3 text-right font-medium">
              Of the size
            </th>
          </tr>
        </thead>
        <tbody>
          {factors.map((s) => {
            const flat = !isRead(s);
            return (
              <tr key={s.id} className="border-t border-line/70">
                <th scope="row" className="py-1.5 pr-3 text-left font-medium">
                  {s.label}
                </th>
                <td className="px-3 py-1.5">
                  <span className="flex flex-wrap items-center gap-x-2">
                    <Verdict scope={s} />
                    {s.verdict === "shared_factor" && breakdownsOf(data, s.id).length > 0 && (
                      <Button
                        variant="ghost"
                        className="px-1.5 text-accent"
                        aria-label={`What changed behind ${s.label}`}
                        onClick={() => {
                          onBreakdown(s.id);
                        }}
                      >
                        What changed?
                      </Button>
                    )}
                  </span>
                </td>
                <td className="px-3 py-1.5 text-right">
                  {flat ? (
                    "—"
                  ) : (
                    <>
                      <Num num={s.top_count} unit="count" label={`${s.label}, top segments`} /> of{" "}
                      <Num num={data.segments} unit="count" label="Segments" />
                    </>
                  )}
                </td>
                <td className="px-3 py-1.5 text-right">
                  <Num
                    num={s.top_share}
                    unit="share"
                    digits={0}
                    label={`${s.label}, share of the movement`}
                  />
                </td>
                <td className="py-1.5 pl-3 text-right">
                  <Num
                    num={s.top_size_share}
                    unit="share"
                    digits={0}
                    label={`${s.label}, share of the size`}
                  />
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function scopeColumns(data: ConcentrationResponse): Column<ConcentrationScope>[] {
  const share = (
    id: string,
    header: string,
    pick: (s: ConcentrationScope) => ConcentrationScope["top_share"],
  ): Column<ConcentrationScope> => ({
    id,
    header,
    align: "right",
    sort: (s) => pick(s)?.value ?? null,
    format: "share",
    render: (s) => <Num num={pick(s)} unit="share" label={`${s.label}, ${header}`} />,
  });
  const plain = (
    id: string,
    header: string,
    pick: (s: ConcentrationScope) => ConcentrationScope["hhi"],
    digits: number,
  ): Column<ConcentrationScope> => ({
    id,
    header,
    align: "right",
    sort: (s) => pick(s)?.value ?? null,
    format: "number",
    render: (s) => <Num num={pick(s)} digits={digits} label={`${s.label}, ${header}`} />,
  });
  return [
    { id: "scope", header: "Scope", sort: (s) => s.label, render: (s) => s.label },
    {
      id: "verdict",
      header: "Verdict",
      sort: (s) => VERDICTS[s.verdict].label,
      render: (s) => VERDICTS[s.verdict].label,
    },
    {
      id: "effect",
      header: "Effect",
      align: "right",
      sort: (s) => s.effect.value,
      format: data.unit as CellFormat,
      render: (s) => <Num num={s.effect} unit={data.unit} compact label={`${s.label}, effect`} />,
    },
    {
      id: "gross",
      header: "Gross movement",
      align: "right",
      sort: (s) => s.gross.value,
      format: data.unit as CellFormat,
      render: (s) => <Num num={s.gross} unit={data.unit} compact label={`${s.label}, gross`} />,
    },
    {
      id: "top_count",
      header: "Top segments",
      align: "right",
      sort: (s) => s.top_count.value,
      format: "count",
      render: (s) => <Num num={s.top_count} unit="count" label={`${s.label}, top segments`} />,
    },
    share("top_share", "Share of the movement", (s) => s.top_share),
    share("top_size_share", "Share of the size", (s) => s.top_size_share),
    share("excess", "Excess over the size", (s) => s.excess),
    plain("hhi", "HHI", (s) => s.hhi, 3),
    plain("hhi_floor", "HHI floor (1/n)", (s) => s.hhi_floor, 3),
    plain("effective", "Effective segments", (s) => s.effective, 1),
  ];
}

function nodeColumns(
  data: ConcentrationResponse,
  meta: MetaSchema,
  onFilter: (path: Record<string, string>) => void,
): Column<NodeRow>[] {
  const money = (
    id: string,
    header: string,
    pick: (r: NodeRow) => NodeRow["node"]["base"],
    change?: boolean,
  ): Column<NodeRow> => ({
    id,
    header,
    align: "right",
    sort: (r) => pick(r).value,
    format: data.unit as CellFormat,
    render: (r) =>
      change ? (
        <Num
          num={pick(r)}
          unit={data.unit}
          compact
          direction={toDirection(
            effectTone(meta, data.metric_id, r.node.factor, pick(r).value),
            metricDirection(meta, data.metric_id),
          )}
          label={`${r.trail.join(" ") || r.node.label}, ${header}`}
        />
      ) : (
        <Num num={pick(r)} unit={data.unit} compact label={`${r.trail.join(" ")}, ${header}`} />
      ),
  });
  return [
    {
      id: "node",
      header: "Segment",
      sort: (r) => r.trail.join(" › "),
      render: (r) => r.trail.join(" › ") || r.node.label,
    },
    {
      id: "dimension",
      header: "Level",
      sort: (r) => r.node.dimension ?? r.node.level,
      render: (r) => (r.node.dimension ? dimensionLabel(meta, r.node.dimension) : r.node.level),
    },
    money("base", "Base", (r) => r.node.base),
    money("comparison", "Comparison", (r) => r.node.comparison),
    money("effect", "Effect", (r) => r.node.effect, true),
    {
      id: "share",
      header: "Share of the movement",
      align: "right",
      sort: (r) => r.node.share?.value ?? null,
      format: "share",
      render: (r) => <Num num={r.node.share} unit="share" />,
    },
    money("size", "Size", (r) => r.node.size),
    ...(data.not_drawn.value > 0
      ? [
          {
            id: "drawn",
            header: "In the treemap",
            sort: (r: NodeRow) => (r.drawn ? "yes" : "no"),
            render: (r: NodeRow) => (r.drawn ? "Yes" : "No"),
          },
        ]
      : []),
    {
      id: "filter",
      header: "Page filter",
      render: (r) =>
        Object.keys(r.node.path).length === 0 ? (
          "—"
        ) : (
          <Button
            variant="ghost"
            size="sm"
            className="px-1.5 text-accent"
            aria-label={`Filter by ${pathLabel(meta, r.node.path)}`}
            onClick={() => {
              onFilter(r.node.path);
            }}
          >
            <Filter aria-hidden className="size-3.5 shrink-0" />
            Filter
          </Button>
        ),
    },
  ];
}

const SWATCHES = [
  ["bg-positive", "Good for the metric"],
  ["bg-negative", "Bad for the metric"],
  ["bg-accent", "A rise, neither good nor bad"],
  ["bg-ink-muted", "A fall, neither good nor bad"],
] as const;

const pathLabel = (meta: MetaSchema, path: Record<string, string>) =>
  Object.entries(path)
    .map(([d, v]) => `${dimensionLabel(meta, d)} ${valueLabel(meta, d, v)}`)
    .join(", ");

function TreemapPanel({ data, tiles }: { data: ConcentrationResponse; tiles: Tile }) {
  const { meta, url } = useApp();
  const index = useMemo(() => indexTiles(tiles), [tiles]);
  const [selectedId, setSelectedId] = useState("");
  const focus = findFocus(tiles, index, url.get("conc_zoom"));
  const zoomTo = (tile: Tile) => {
    url.patch({ conc_zoom: encodeFocus(tile) });
  };
  const trail = tilePath(index, focus.id);
  const selected = index.get(selectedId) ?? null;
  const option = useMemo(() => treemapOption(focus, data, meta), [focus, data, meta]);
  const choices = useMemo(() => {
    const seen = new Set<string>();
    return [...(focus.id === tiles.id ? [] : [focus]), ...visibleTiles(focus)].filter((t) => {
      if (seen.has(t.id)) return false;
      seen.add(t.id);
      return true;
    });
  }, [focus, tiles.id]);
  const rows = useMemo(() => nodeRows(data), [data]);
  const filter = (path: Record<string, string>) => {
    url.patch({ filters: encodeFilters(withPath(url.filters, path)) });
  };
  const pickable = selected && Object.keys(selected.path).length > 0 ? selected : null;
  const zoomable = selected?.children?.length && selected.id !== focus.id ? selected : null;
  return (
    <Panel
      title="Treemap of the change"
      hint="Area is the size of the segments, colour is their effect on the metric. Every factor draws the same area: each splits the same segments, except those with one value for the whole selection. Click a tile to zoom in; the path above the chart leads back."
    >
      <nav aria-label="Zoom path" className="mb-2 flex flex-wrap items-center gap-1 text-sm">
        <Button
          variant="ghost"
          size="sm"
          disabled={trail.length < 2}
          onClick={() => {
            zoomTo(trail.at(-2) ?? tiles);
          }}
        >
          <ZoomOut aria-hidden className="size-4" />
          Zoom out
        </Button>
        <ol className="flex flex-wrap items-center gap-0.5">
          {trail.map((t, i) => (
            <li key={t.id} className="flex items-center gap-0.5">
              {i > 0 && <ChevronRight aria-hidden className="size-3.5 text-ink-muted" />}
              {i === trail.length - 1 ? (
                <span aria-current="location" className="px-1.5 font-semibold">
                  {t.name}
                </span>
              ) : (
                <Button
                  variant="ghost"
                  size="sm"
                  className="px-1.5 text-accent"
                  onClick={() => {
                    zoomTo(t);
                  }}
                >
                  {t.name}
                </Button>
              )}
            </li>
          ))}
        </ol>
      </nav>
      <Chart
        option={option}
        height={480}
        label={`Treemap of the change of ${data.metric_label}: factor, then ${data.dims.map((d) => dimensionLabel(meta, d)).join(", then ")}. Area is size, colour is effect. Showing ${trail.map((t) => t.name).join(" › ")}.`}
        onSelect={(event) => {
          const id = (event.data as Partial<Tile> | undefined)?.id;
          const tile = id === undefined ? undefined : index.get(id);
          if (!tile) return;
          setSelectedId(tile.id);
          if (tile.children?.length && tile.id !== focus.id) zoomTo(tile);
        }}
      />
      <ul
        className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-xs text-ink-muted"
        aria-label="Colours"
      >
        {SWATCHES.map(([swatch, text]) => (
          <li key={text} className="flex items-center gap-1.5">
            <span aria-hidden className={`size-2.5 rounded-xs ${swatch}`} />
            {text}
          </li>
        ))}
        <li>Darker is a larger effect among tiles of the same level. ▲ rise, ▼ fall.</li>
      </ul>
      <div className="mt-3 flex flex-wrap items-center gap-3" data-print="hide">
        <Select
          label="Tile"
          value={selected?.id ?? ""}
          options={[
            { value: "", label: "None" },
            ...choices.map((t) => ({ value: t.id, label: t.trail.join(" › ") })),
          ]}
          onChange={setSelectedId}
        />
        <Button
          disabled={!zoomable}
          onClick={() => {
            if (zoomable) zoomTo(zoomable);
          }}
        >
          <ZoomIn aria-hidden className="size-4" />
          Zoom in
        </Button>
        <Button
          disabled={!pickable}
          onClick={() => {
            if (pickable) filter(pickable.path);
          }}
        >
          <Filter aria-hidden className="size-4" />
          {pickable ? `Filter by ${pathLabel(meta, pickable.path)}` : "Filter by the selected tile"}
        </Button>
        <p className="text-sm text-ink-muted" data-testid="selected-tile">
          {selected && !pickable && "A whole factor has no segment to filter by."}
          {!selected && "Click a tile or choose one to select it."}
        </p>
      </div>
      {data.not_drawn.value > 0 && (
        <p className="mt-2 text-xs text-ink-muted" data-testid="not-drawn">
          <Num num={data.not_drawn} unit="count" label="Segments without area" /> of{" "}
          <Num num={data.segments} unit="count" label="Segments" /> segments have no size in the
          base period, so they have no tile. They are in the table.
        </p>
      )}
      <ChartTable
        columns={nodeColumns(data, meta, filter)}
        rows={rows}
        rowKey={(r) => r.node.id}
        caption={`Hierarchy of the change of ${data.metric_label}`}
        exportName="change-concentration"
        exportScope={{
          range: period(data.comparison.start, data.comparison.end),
          facts: [
            ["Order of the dimensions", data.dims.map((d) => dimensionLabel(meta, d)).join(", ")],
          ],
        }}
      />
    </Panel>
  );
}

/** The largest segments of a scope, each with a way to filter the page by it. */
function LargestSegments({
  data,
  scope,
}: {
  data: ConcentrationResponse;
  scope: ConcentrationScope;
}) {
  const { meta, url } = useApp();
  const factor = scope.id === "total" ? null : scope.id;
  const direction = metricDirection(meta, data.metric_id);
  return (
    <Panel
      title="Largest segments"
      hint={`The segments with the largest effect in the scope: ${scope.label}. A filter keeps the page on one of them.`}
    >
      {scope.top.length === 0 ? (
        <p className="text-ink-muted">
          {scope.verdict === "shared_factor"
            ? "One value for the whole selection, so no segment can be named. Filter by a value to see how it changed there."
            : "No segment moved in this scope."}
        </p>
      ) : (
        <div className="max-w-3xl overflow-x-auto">
          <table className="w-full text-sm">
            <caption className="sr-only">Largest segments, {scope.label}</caption>
            <thead>
              <tr className="text-left text-xs text-ink-muted">
                <th scope="col" className="py-1.5 pr-3 font-medium">
                  Segment
                </th>
                <th scope="col" className="px-3 py-1.5 text-right font-medium">
                  Effect
                </th>
                <th scope="col" className="px-3 py-1.5 text-right font-medium">
                  Of the movement
                </th>
                <th scope="col" className="py-1.5 pl-3 text-right font-medium">
                  Of the size
                </th>
              </tr>
            </thead>
            <tbody>
              {scope.top.map((t) => {
                const label = segmentLabel(meta, t.key);
                return (
                  <tr key={JSON.stringify(t.key)} className="border-t border-line/70">
                    <th scope="row" className="py-1 pr-3 text-left font-normal">
                      <Button
                        variant="ghost"
                        size="sm"
                        className="px-1.5 text-accent"
                        aria-label={`Filter by ${label}`}
                        onClick={() => {
                          url.patch({ filters: encodeFilters(withPath(url.filters, t.key)) });
                        }}
                      >
                        <Filter aria-hidden className="size-3.5 shrink-0" />
                        {label}
                      </Button>
                    </th>
                    <td className="px-3 py-1 text-right">
                      <Num
                        num={t.effect}
                        unit={data.unit}
                        compact
                        direction={toDirection(
                          effectTone(meta, data.metric_id, factor, t.effect.value),
                          direction,
                        )}
                        label={`${label}, effect`}
                      />
                    </td>
                    <td className="px-3 py-1 text-right">
                      <Num
                        num={t.share}
                        unit="share"
                        digits={0}
                        label={`${label}, share of the movement`}
                      />
                    </td>
                    <td className="py-1 pl-3 text-right">
                      <Num
                        num={t.size_share}
                        unit="share"
                        digits={0}
                        label={`${label}, share of the size`}
                      />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

function Concentration({ data }: { data: ConcentrationResponse }) {
  const { meta, url } = useApp();
  const total = data.scopes.find((s) => s.id === "total");
  const scope = data.scopes.find((s) => s.id === url.get("conc_scope")) ?? total;
  const tiles = useMemo(() => buildTiles(data, meta), [data, meta]);
  const breakdown = useRef<HTMLElement>(null);
  /** The breakdown was asked for from the table below it: it appears above and takes the focus. */
  const wanted = useRef(false);
  useEffect(() => {
    if (!wanted.current || !breakdown.current) return;
    wanted.current = false;
    breakdown.current.focus();
  });
  const located =
    scope?.verdict === "shared_factor" && breakdownsOf(data, scope.id).length > 0 ? scope : null;
  return (
    <div className="space-y-5">
      {scope && (
        <Panel
          title="Concentration of the change"
          hint="Whether a few segments carry the movement or all of them do. The limits are conventions."
          actions={
            data.scopes.length > 1 && (
              <Select
                label="Scope"
                value={scope.id}
                options={data.scopes.map((s) => ({ value: s.id, label: s.label }))}
                onChange={(id) => {
                  url.patch({ conc_scope: id === "total" ? undefined : id });
                }}
              />
            )
          }
        >
          <div className="flex flex-wrap items-center gap-3">
            <Verdict scope={scope} />
            <VerdictSentence scope={scope} segments={data.segments} className="text-base" />
          </div>
          <Reading scope={scope} />
          {located && (
            <SharedBreakdown
              ref={breakdown}
              data={data}
              factor={located.id}
              label={located.label}
            />
          )}
          {isRead(scope) && (
            <div className="mt-3">
              <Figures scope={scope} unit={data.unit} />
            </div>
          )}
          <div className="mt-3">
            {/* The one about the length of the periods stands at the tables, when they are there. */}
            <Notices notices={data.notices.filter((n) => !located || n.code !== LENGTH_NOTICE)} />
          </div>
          {!isExact(data) && (
            <p
              data-testid="residual"
              className="mt-3 inline-block rounded border border-warning/40 bg-warning-tint px-2.5 py-1 text-sm font-semibold text-warning"
            >
              Residual:{" "}
              <Num
                num={data.residual}
                text={residual(data.residual.value, data.unit)}
                label="Residual"
              />{" "}
              of the change is not explained.
            </p>
          )}
          <FactorVerdicts
            data={data}
            onBreakdown={(factor) => {
              wanted.current = true;
              if (located?.id === factor) breakdown.current?.focus();
              else url.patch({ conc_scope: factor });
            }}
          />
          <ChartTable
            columns={scopeColumns(data)}
            rows={data.scopes}
            rowKey={(s) => s.id}
            caption={`Concentration of the change of ${data.metric_label}`}
            exportName="change-concentration-scopes"
            exportScope={{
              range: period(data.comparison.start, data.comparison.end),
              facts: [["Segments", String(data.segments.value)]],
            }}
          />
        </Panel>
      )}
      {tiles && <TreemapPanel data={data} tiles={tiles} />}
      {scope && <LargestSegments data={data} scope={scope} />}
    </div>
  );
}

/** Where the change of a metric sits: the segments that carry it (ADR-0022, F3). */
export function ConcentrationView() {
  const { meta, scope, url } = useApp();
  const standard = meta.zero_modes[0]?.id;
  const zeroMode = url.zeroMode ?? standard;
  const dims = parseDims(url.get("conc_dims"), meta.segment_by);
  const query = useConcentrationQuery({
    ...scope,
    ...(zeroMode ? { zero_mode: zeroMode as NonNullable<ConcentrationQuery["zero_mode"]> } : {}),
    dims,
  });

  const orders = dimensionOrders(meta.segment_by);
  const controls = (
    <>
      {orders.length > 1 && (
        <Select
          label="Order of the dimensions"
          value={dims.join(",")}
          options={orders.map((o) => ({
            value: o.join(","),
            label: o.map((d) => dimensionLabel(meta, d)).join(" › "),
          }))}
          onChange={(value) => {
            url.patch({ conc_dims: value === meta.segment_by.join(",") ? undefined : value });
          }}
        />
      )}
      {zeroMode && (
        <Segmented
          label="Treatment of zero segments"
          value={zeroMode}
          options={meta.zero_modes.map((m) => ({ value: m.id, label: m.label }))}
          onChange={(id) => {
            url.patch({ zero_mode: id === standard ? undefined : id });
          }}
        />
      )}
    </>
  );
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-2">{controls}</div>
      <QueryState
        query={query}
        height={640}
        empty={(d) =>
          (d.segments.value === 0 || d.nodes.length === 0) && (
            <EmptyState title="No segments in this selection">
              Choose another period or remove a filter.
            </EmptyState>
          )
        }
      >
        {(d) => <Concentration key={`${d.data_version}:${d.dims.join(",")}`} data={d} />}
      </QueryState>
    </div>
  );
}
