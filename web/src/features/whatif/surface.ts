/**
 * The safe operating zone (ADR-0022, F2): which pair of levers the map varies, the request it
 * sends, and the chart option it draws. Everything here is pure, so the tests can reach it.
 */
import { OUTCOMES, type OutcomeId } from "@/api/contract";
import type {
  LeverMeta,
  MetaSchema,
  SimulateRequest,
  SurfaceCell,
  SurfaceRequest,
  SurfaceResponse,
  WhatIfResponse,
} from "@/api/types";
import { axisLabel, axisLine, axisName as axisTitle } from "@/components/chart/axis";
import { type TooltipRow, tooltipHtml } from "@/components/chart/ChartTooltip";
import type { ChartOption, CustomSeriesOption } from "@/components/chart/echarts";
import { arrow, changeByUnit, exactPercent, percent } from "@/lib/format";
import { dimensionLabel, valueLabel } from "@/state/appContext";
import type { Filters, Levers } from "@/state/urlState";
import { color, rgb } from "@/theme/tokens";
import { EVERYTHING, keyLabel } from "./LeverPanel";

/** Points per axis; the API accepts odd numbers from 5 to 21. */
export const SURFACE_SIZE = 15;

export interface Axis {
  lever: string;
  key: string;
}

export interface AxisOption extends Axis {
  /** Name of the lever and of its value, such as the one in the sliders. */
  label: string;
  kind: string;
}

export const sameAxis = (a: Axis, b: Axis) => a.lever === b.lever && a.key === b.key;

/** `<lever>:<key>`, as in the link. */
export const encodeAxis = (axis: Axis) => `${axis.lever}:${axis.key}`;

export function parseAxis(text: string | null | undefined): Axis | null {
  if (!text) return null;
  const at = text.indexOf(":");
  return at > 0 && at < text.length - 1
    ? { lever: text.slice(0, at), key: text.slice(at + 1) }
    : null;
}

const keysOf = (meta: MetaSchema, lever: LeverMeta, filters: Filters): string[] => {
  if (lever.by === null) return [EVERYTHING];
  const all = meta.dimensions.find((d) => d.id === lever.by)?.values ?? [];
  const kept = filters[lever.by];
  // A value that the filter leaves out has no effect, so an axis on it would be flat.
  return kept ? all.filter((v) => kept.includes(v)) : all;
};

/** Every lever with every value of its dimension; a lever without a dimension uses `*`. */
export function axisOptions(meta: MetaSchema, filters: Filters): AxisOption[] {
  return (meta.whatif?.levers ?? []).flatMap((lever) =>
    keysOf(meta, lever, filters).map((key) => ({
      lever: lever.id,
      key,
      kind: lever.kind,
      label: axisName(meta, lever.id, key),
    })),
  );
}

/** The name of a lever and, when it has a dimension, of the value the axis moves. */
export function axisName(meta: MetaSchema, lever: string, key: string): string {
  const label = meta.whatif?.levers.find((l) => l.id === lever)?.label ?? lever;
  return key === EVERYTHING ? label : `${label} ${keyLabel(meta, lever, key)}`;
}

type Elasticity = WhatIfResponse["elasticity"][number];

/** True when the interval of a group leaves out zero, so the data do show how it reacts. */
export const identified = (e: Elasticity) => e.ci95_low.value > 0 || e.ci95_high.value < 0;

/**
 * Where a link without axes starts: a value of a lever whose group has an elasticity (a rate), best
 * one whose reaction is measured, against a lever of another kind. Without such a pair, the first
 * two different levers.
 */
export function defaultAxes(
  options: AxisOption[],
  elasticity: Elasticity[],
): [AxisOption, AxisOption] | null {
  const rated = options.filter((o) => elasticity.some((e) => e.group === o.key));
  const first =
    rated.find((o) => elasticity.some((e) => e.group === o.key && identified(e))) ??
    rated[0] ??
    options[0];
  const second =
    options.find((o) => o.kind !== first?.kind) ??
    options.find((o) => o.lever !== first?.lever) ??
    options.find((o) => first && !sameAxis(o, first));
  return first && second ? [first, second] : null;
}

/** The axes of the link where they are valid and differ; otherwise the default pair. */
export function resolveAxes(
  options: AxisOption[],
  x: string | null | undefined,
  y: string | null | undefined,
  elasticity: Elasticity[],
): [AxisOption, AxisOption] | null {
  const find = (text: string | null | undefined) => {
    const axis = parseAxis(text);
    return axis ? options.find((o) => sameAxis(o, axis)) : undefined;
  };
  const [px, py] = [find(x), find(y)];
  if (px && py && !sameAxis(px, py)) return [px, py];
  return defaultAxes(options, elasticity);
}

/** The levers without the given values, and without levers that have nothing left. */
export function leversWithout(levers: Levers, axes: Axis[]): Levers {
  const out: Levers = {};
  for (const [lever, values] of Object.entries(levers)) {
    const kept = Object.entries(values).filter(
      ([key]) => !axes.some((axis) => sameAxis({ lever, key }, axis)),
    );
    if (kept.length > 0) out[lever] = Object.fromEntries(kept);
  }
  return out;
}

/**
 * The request: the scenario without the two lever values that the axes override, so a slider of an
 * axis does not ask again.
 */
export function surfaceRequest(request: SimulateRequest, x: Axis, y: Axis): SurfaceRequest {
  return {
    filters: request.filters ?? {},
    levers: leversWithout(request.levers ?? {}, [x, y]),
    use_elasticity: request.use_elasticity,
    size: SURFACE_SIZE,
    x: { lever: x.lever, key: x.key },
    y: { lever: y.lever, key: y.key },
  };
}

/** The change of the chosen outcome in a cell; `null` where the profile has no such outcome. */
export const cellValue = (cell: SurfaceCell, outcome: OutcomeId): number | null =>
  cell[outcome]?.value ?? null;

/** The outcome to draw: the page's, or revenue when the profile has no costs. */
export const outcomeOf = (surface: SurfaceResponse, wanted: OutcomeId): OutcomeId =>
  surface.cells.some((c) => c[wanted]) ? wanted : OUTCOMES[0];

/** The outcome that the map does not draw. */
export const otherOutcome = (outcome: OutcomeId): OutcomeId =>
  OUTCOMES.find((id) => id !== outcome) ?? outcome;

/** Lever values on the axis; one more digit only where two labels would be the same. */
export function axisLabels(values: number[]): string[] {
  const labels = values.map((v) => percent(v, { signed: true, digits: 0 }));
  return new Set(labels).size === labels.length
    ? labels
    : values.map((v) => percent(v, { signed: true, digits: 1 }));
}

/**
 * Position of a lever value among the points of an axis: the index of the point, plus the share
 * of the way to the next one. The steps are uneven (one value is snapped to 0), so the position is
 * found segment by segment and never from the value alone.
 */
export function toIndex(values: number[], value: number): number {
  const last = values.length - 1;
  const [first = 0, end = 0] = [values[0], values[last]];
  if (value <= first) return 0;
  if (value >= end) return last;
  const i = values.findIndex((v, k) => k < last && value >= v && value <= (values[k + 1] ?? v));
  const [a = 0, b = 0] = [values[i], values[i + 1]];
  return b === a ? i : i + (value - a) / (b - a);
}

type RGB = readonly [number, number, number];
/** The fill of a cell without a change; the legend draws the same. */
export const NEUTRAL_FILL = color.surfaceSunken;
const NEUTRAL = rgb(NEUTRAL_FILL);
const GAIN = rgb(color.positive);
const LOSS = rgb(color.negative);
/** The strongest cell is not the darkest colour: the hatching has to stay visible on it. */
const STRONGEST = 0.7;
/** A change that is not zero must not look like none. */
const FAINTEST = 0.12;

const mix = (to: RGB, share: number) =>
  `rgb(${NEUTRAL.map((from, i) => Math.round(from + ((to[i] ?? from) - from) * share)).join(",")})`;

/** Green for a gain, red for a loss, grey for zero; the depth follows the size, symmetric. */
export function cellColor(value: number | null, scale: number): string {
  if (value === null || value === 0 || scale <= 0) return mix(NEUTRAL, 0);
  const share = Math.min(1, Math.abs(value) / scale);
  return mix(value > 0 ? GAIN : LOSS, FAINTEST + (STRONGEST - FAINTEST) * share);
}

/** The largest change in size, over every cell: one scale for gains and losses. */
export const scaleOf = (cells: SurfaceCell[], outcome: OutcomeId) =>
  Math.max(0, ...cells.map((c) => Math.abs(cellValue(c, outcome) ?? 0)));

export type Hatch = "none" | "diagonal" | "cross";

/** Cells that do not rest on the data get a pattern; a reaction nobody measured gets its own. */
export const hatchOf = (reliability: SurfaceCell["reliability"]): Hatch =>
  reliability === "in_observed_range"
    ? "none"
    : reliability === "unidentified_elasticity"
      ? "cross"
      : "diagonal";

/** Lines of the hatching: dark on every fill, at least 3:1 (WCAG 1.4.11). */
export const HATCH = color.ink;

export type Segment = [number, number, number, number];

/** Hatching of a `w` by `h` box, cut at its edges: diagonal lines, and the other way for a cross. */
export function hatchSegments(w: number, h: number, hatch: Hatch, gap = 7): Segment[] {
  if (hatch === "none") return [];
  const out: Segment[] = [];
  for (let s = gap; s < w + h; s += gap) {
    const [a, b] = [Math.min(w, s), Math.max(0, s - h)];
    out.push([a, s - a, b, s - b]);
  }
  if (hatch === "cross") {
    for (let d = -h + gap; d < w; d += gap) {
      const [a, b] = [Math.max(0, d), Math.min(w, d + h)];
      out.push([a, a - d, b, b - d]);
    }
  }
  return out;
}

export const pathOf = (segments: Segment[], x: number, y: number) =>
  segments.map(([x0, y0, x1, y1]) => `M${x + x0} ${y + y0}L${x + x1} ${y + y1}`).join("");

/**
 * What the page says about a cell, in words. A cell is one point estimate, so it never says "safe":
 * next to the break-even line the simulator gives a loss almost as often as a gain. The verdict refers to one output of the profile
 * (`surface.output`), whichever outcome the map shows, so the sentence names it.
 */
export function reading(cell: SurfaceCell, output: string): string {
  if (cell.reliability === "in_observed_range") {
    return `${cell.safe ? "No loss" : "Loss"} in ${output} at the point estimate`;
  }
  return {
    unidentified_elasticity: "Not counted: reaction not measured",
    extrapolated: "Not counted: outside the changes seen",
    reaction_ignored: "Not counted: reaction switched off",
  }[cell.reliability];
}

export interface Summary {
  safe: number;
  total: number;
  /** Cells that are hatched: not claimed to be safe whatever they show. */
  unclaimed: number;
  /** Cells without hatching that lose. */
  losses: number;
  /** Of the hatched: the reaction of demand is not measured. */
  unmeasured: number;
  /** Of the hatched: outside the changes seen in history, or with the reaction switched off. */
  outside: number;
  /** Hatched cells that do not lose the output that safety refers to. */
  looksFine: number;
}

export function summarize(surface: SurfaceResponse): Summary {
  const cells = surface.cells;
  const unclaimed = cells.filter((c) => c.reliability !== "in_observed_range");
  return {
    safe: cells.filter((c) => c.safe).length,
    total: cells.length,
    unclaimed: unclaimed.length,
    unmeasured: cells.filter((c) => hatchOf(c.reliability) === "cross").length,
    outside: cells.filter((c) => hatchOf(c.reliability) === "diagonal").length,
    losses: cells.filter((c) => c.reliability === "in_observed_range" && !c.safe).length,
    looksFine: unclaimed.filter((c) => (cellValue(c, surface.output) ?? 0) >= 0).length,
  };
}

/** Where the sliders stand on the grid, in grid positions; `null` outside it. */
export function markerOf(
  surface: SurfaceResponse,
  levers: Levers,
): { ix: number; iy: number } | null {
  const at = (axis: SurfaceResponse["x"]) => {
    const values = axis.values.map((v) => v.value);
    const value = levers[axis.lever]?.[axis.key] ?? 0;
    const [low = 0, high = 0] = [values[0], values.at(-1)];
    return value < low - 1e-9 || value > high + 1e-9 ? null : toIndex(values, value);
  };
  const [ix, iy] = [at(surface.x), at(surface.y)];
  return ix === null || iy === null ? null : { ix, iy };
}

export interface SurfaceNames {
  x: string;
  y: string;
  /** Labels of the outcomes. */
  outcome: Record<OutcomeId, string>;
}

export interface SurfaceView {
  surface: SurfaceResponse;
  outcome: OutcomeId;
  names: SurfaceNames;
  marker: { ix: number; iy: number } | null;
}

const money = (v: number) => `${arrow(v)} ${changeByUnit(v, "money", { compact: true })}`;
const tone = (v: number | null): TooltipRow["tone"] =>
  v === null || v === 0 ? undefined : v > 0 ? "positive" : "negative";

/** The tooltip of a cell: where it is, the change of both outcomes, and how far to trust it. */
export function cellTooltip(view: SurfaceView, index: number): string {
  const { surface, outcome, names } = view;
  const cell = surface.cells[index];
  const [vx, vy] = [surface.x.values[cell?.ix ?? -1], surface.y.values[cell?.iy ?? -1]];
  if (!cell || !vx || !vy) return "";
  const other = otherOutcome(outcome);
  const otherValue = cellValue(cell, other);
  const shown = cellValue(cell, outcome) ?? 0;
  return tooltipHtml({
    title: `${names.x} ${exactPercent(vx.value, { signed: true })}`,
    subtitle: `${names.y} ${exactPercent(vy.value, { signed: true })}`,
    rows: [
      { label: names.outcome[outcome], value: money(shown), tone: tone(shown) },
      ...(otherValue === null
        ? []
        : [{ label: names.outcome[other], value: money(otherValue), tone: tone(otherValue) }]),
      { label: "Reading", value: reading(cell, names.outcome[surface.output]) },
    ],
  });
}

type RenderApi = Parameters<NonNullable<CustomSeriesOption["renderItem"]>>[1];

/** Pixel size of one grid step; the cartesian system that the chart uses always has one. */
const unitSize = (api: RenderApi): number[] =>
  (api.size?.([1, 1]) as number[] | undefined) ?? [0, 0];

const cellOf = (data: unknown): { ix: number; iy: number } | null => {
  if (typeof data !== "object" || data === null) return null;
  const { ix, iy } = data as Record<string, unknown>;
  return typeof ix === "number" && typeof iy === "number" ? { ix, iy } : null;
};

/** The cell that a click or hover event of the chart is about. */
export const cellOfEvent = (event: { data?: unknown }) => cellOf(event.data);

export function surfaceOption(view: SurfaceView): ChartOption {
  const { surface, outcome, names, marker } = view;
  const xs = surface.x.values.map((v) => v.value);
  const ys = surface.y.values.map((v) => v.value);
  const scale = scaleOf(surface.cells, outcome);
  const contour = surface.contours.find((c) => c.output === outcome);

  const categories = (values: number[], name: string, gap: number) => ({
    type: "category" as const,
    data: axisLabels(values),
    boundaryGap: true,
    axisLabel: { ...axisLabel, fontSize: 11, interval: 0, hideOverlap: true },
    axisLine,
    axisTick: { show: false },
    splitLine: { show: false },
    name,
    nameLocation: "middle" as const,
    nameGap: gap,
    nameTextStyle: axisTitle,
  });

  return {
    grid: { left: 84, right: 12, top: 8, bottom: 56 },
    xAxis: categories(xs, names.x, 34),
    yAxis: categories(ys, names.y, 60),
    tooltip: {
      trigger: "item",
      formatter: (params) => {
        const first = Array.isArray(params) ? params[0] : params;
        return cellTooltip(view, first?.dataIndex ?? -1);
      },
    },
    series: [
      {
        type: "custom",
        name: "Cells",
        encode: { x: 0, y: 1 },
        data: surface.cells.map((c) => ({
          value: [c.ix, c.iy, cellValue(c, outcome)],
          ix: c.ix,
          iy: c.iy,
        })),
        renderItem: (params, api) => {
          const cell = surface.cells[params.dataIndex];
          if (!cell) return null;
          const [cx = 0, cy = 0] = api.coord([cell.ix, cell.iy]);
          const [w = 0, h = 0] = unitSize(api);
          const [x, y] = [cx - w / 2 + 0.5, cy - h / 2 + 0.5];
          const box = { x, y, width: w - 1, height: h - 1 };
          const lines = hatchSegments(w - 1, h - 1, hatchOf(cell.reliability));
          const value = cellValue(cell, outcome);
          return {
            type: "group",
            children: [
              {
                type: "rect",
                shape: box,
                style: { fill: cellColor(value, scale) },
              },
              // The direction is also an arrow, so it does not rest on red against green.
              ...(value
                ? [
                    {
                      type: "text" as const,
                      silent: true,
                      z2: 2,
                      style: {
                        text: arrow(value),
                        x: cx,
                        y: cy,
                        fill: color.ink,
                        fontSize: Math.max(7, Math.min(10, h / 2)),
                        textAlign: "center" as const,
                        textVerticalAlign: "middle" as const,
                      },
                    },
                  ]
                : []),
              ...(lines.length > 0
                ? [
                    {
                      type: "path" as const,
                      silent: true,
                      shape: { pathData: pathOf(lines, x, y) },
                      style: {
                        fill: "none",
                        stroke: HATCH,
                        lineWidth: 1,
                      },
                    },
                  ]
                : []),
            ],
          };
        },
      },
      {
        type: "custom",
        name: "Break-even and sliders",
        silent: true,
        z: 5,
        data: [[0, 0]],
        encode: { x: 0, y: 1 },
        renderItem: (_params, api) => {
          const [ox = 0, oy = 0] = api.coord([0, 0]);
          const [w = 0, h = 0] = unitSize(api);
          const up = (api.coord([0, 1])[1] ?? oy) < oy ? -1 : 1;
          const at = (fx: number, fy: number): [number, number] => [ox + fx * w, oy + up * fy * h];
          const lines = (contour?.lines ?? []).map((l) => {
            const [x0, y0] = at(toIndex(xs, l.x0.value), toIndex(ys, l.y0.value));
            const [x1, y1] = at(toIndex(xs, l.x1.value), toIndex(ys, l.y1.value));
            return { x1: x0, y1: y0, x2: x1, y2: y1 };
          });
          const [mx = 0, my = 0] = marker ? at(marker.ix, marker.iy) : [];
          return {
            type: "group",
            children: [
              // A white edge keeps the dashed line readable on dark cells.
              ...lines.map((shape) => ({
                type: "line" as const,
                shape,
                style: { stroke: color.surface, lineWidth: 5, opacity: 0.9 },
              })),
              ...lines.map((shape) => ({
                type: "line" as const,
                shape,
                style: { stroke: color.ink, lineWidth: 2, lineDash: [6, 4] },
              })),
              ...(marker
                ? [
                    {
                      type: "polygon" as const,
                      shape: {
                        points: [
                          [mx, my - 9],
                          [mx + 9, my],
                          [mx, my + 9],
                          [mx - 9, my],
                        ],
                      },
                      style: { fill: color.accent, stroke: color.surface, lineWidth: 2 },
                    },
                  ]
                : []),
            ],
          };
        },
      },
    ],
  };
}

/** Names for the two axes and both outcomes, as the page shows them. */
export function namesOf(
  meta: MetaSchema,
  surface: SurfaceResponse,
  outcome: (id: OutcomeId) => string,
): SurfaceNames {
  return {
    x: axisName(meta, surface.x.lever, surface.x.key),
    y: axisName(meta, surface.y.lever, surface.y.key),
    outcome: Object.fromEntries(OUTCOMES.map((id) => [id, outcome(id)])) as Record<
      OutcomeId,
      string
    >,
  };
}

/** The group of a lever axis, in words, for the sentence about unmeasured reactions. */
export function groupName(meta: MetaSchema, group: string): string {
  const owner = meta.dimensions.find((d) => d.values.includes(group));
  return owner ? valueLabel(meta, owner.id, group) : group;
}

/** Heading of a column that holds one axis. */
export const axisHeader = (meta: MetaSchema, axis: SurfaceResponse["x"]) =>
  axis.dimension
    ? `${axis.lever_label}, ${dimensionLabel(meta, axis.dimension)}`
    : axis.lever_label;
