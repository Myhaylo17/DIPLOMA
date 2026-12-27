import type {
  ConcentrationNode,
  ConcentrationResponse,
  ConcentrationScope,
  MetaSchema,
} from "@/api/types";
import { type ChartTooltipProps, tooltipHtml } from "@/components/chart/ChartTooltip";
import type { ChartOption, TreemapSeriesOption } from "@/components/chart/echarts";
import type { Tone } from "@/components/chart/waterfall";
import { arrow, byUnit, changeByUnit, percent } from "@/lib/format";
import { dimensionLabel, isStructureFactor, metricDirection } from "@/state/appContext";
import type { Filters } from "@/state/urlState";
import { color } from "@/theme/tokens";

export type Verdict = ConcentrationScope["verdict"];

export const VERDICTS: Record<
  Verdict,
  { label: string; tone: "accent" | "neutral"; meaning: string }
> = {
  localized: {
    label: "Localized",
    tone: "accent",
    meaning: "A few segments carry more of the movement than their size would suggest.",
  },
  systemic: {
    label: "Systemic",
    tone: "neutral",
    meaning: "No small group carries at least half of the movement and clearly more than its size.",
  },
  no_change: {
    label: "No change",
    tone: "neutral",
    meaning: "Nothing moved, so there is nothing to locate.",
  },
  shared_factor: {
    label: "Not located",
    tone: "neutral",
    meaning:
      "This factor has one value for the whole selection. Its effect is split by the size of the segments, which does not show where it changed.",
  },
  too_few_segments: {
    label: "Too few segments",
    tone: "neutral",
    meaning: "With fewer than three segments the largest one always carries about half.",
  },
};

/** Whether a scope has a group of largest segments and indices to read. */
export const isRead = (scope: ConcentrationScope): boolean =>
  scope.verdict === "localized" || scope.verdict === "systemic";

/** The figures of a concentration in plain words, for the page's reading aid. */
export const FIGURE_HELP = [
  [
    "Share of the movement",
    "Of the movement of all segments, each counted without its sign, the part that the largest segments carry.",
  ],
  [
    "Share of the size",
    "The part of the business that the same segments hold. A group is localized when it carries much more of the movement than it holds of the size.",
  ],
  [
    "HHI",
    "The sum of the squared shares of the movement. 1 means one segment carries it all; the floor, 1 divided by the number of segments, means they carry equal parts.",
  ],
  [
    "Effective number of segments",
    "One divided by the HHI: how many equal segments would spread the movement as it is spread here.",
  ],
] as const;

/** Whether the nodes add up to the change; the API's float error of a rounding is not a residual. */
export function isExact(data: ConcentrationResponse): boolean {
  const scale = Math.max(
    1,
    ...data.nodes.flatMap((n) => [Math.abs(n.base.value), Math.abs(n.comparison.value)]),
  );
  return Math.abs(data.residual.value) <= 1e-9 * scale;
}

/**
 * Good, bad or neither, by the rule of the page: a structure (mix) factor has no verdict, and
 * neither has a metric without a direction. `nothing` is the size of a float error.
 */
export function effectTone(
  meta: MetaSchema,
  metricId: string,
  factor: string | null,
  value: number,
  nothing = 0,
): Tone {
  const direction = metricDirection(meta, metricId);
  if (Math.abs(value) <= nothing || direction === "neutral") return "neutral";
  if (factor !== null && isStructureFactor(meta, factor)) return "neutral";
  return value > 0 === (direction === "good-up") ? "positive" : "negative";
}

/** All orders of the dimensions, the order of the profile first. */
export function dimensionOrders(segmentBy: readonly string[]): string[][] {
  if (segmentBy.length <= 1) return [[...segmentBy]];
  return segmentBy.flatMap((first, i) =>
    dimensionOrders([...segmentBy.slice(0, i), ...segmentBy.slice(i + 1)]).map((rest) => [
      first,
      ...rest,
    ]),
  );
}

/** The order in `conc_dims`, or the profile's own when the link names none or a wrong one. */
export function parseDims(text: string | undefined, segmentBy: readonly string[]): string[] {
  const asked = text?.split(",") ?? [];
  const valid =
    asked.length === segmentBy.length &&
    new Set(asked).size === asked.length &&
    asked.every((d) => segmentBy.includes(d));
  return valid ? asked : [...segmentBy];
}

/** The filter of a page that keeps only the given values, on top of the filters it has. */
export function withPath(filters: Filters | null, path: Record<string, string>): Filters {
  return {
    ...filters,
    ...Object.fromEntries(Object.entries(path).map(([dimension, value]) => [dimension, [value]])),
  };
}

export interface Tile {
  id: string;
  parent: string | null;
  name: string;
  /** Area: the size of the segments under it. */
  value: number;
  level: ConcentrationNode["level"];
  factor: string | null;
  dimension: string | null;
  path: Record<string, string>;
  /** Names from the factor down to this tile. */
  trail: string[];
  base: number;
  comparison: number;
  effect: number;
  share: number | null;
  tone: Tone;
  itemStyle: { color: string };
  label: { color: string };
  children?: Tile[];
}

function hex(text: string): [number, number, number] {
  const n = Number.parseInt(text.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

const toHex = (rgb: number[]) =>
  `#${rgb.map((c) => Math.round(c).toString(16).padStart(2, "0")).join("")}`;

/** `t` of the way from `from` to `to`. */
export function mix(from: string, to: string, t: number): string {
  const target = hex(to);
  return toHex(hex(from).map((c, i) => c + ((target[i] ?? c) - c) * t));
}

function luminance(text: string): number {
  const [r, g, b] = hex(text).map((c) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * (r ?? 0) + 0.7152 * (g ?? 0) + 0.0722 * (b ?? 0);
}

/** WCAG contrast ratio of two colours. */
export function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return ((hi ?? 0) + 0.05) / ((lo ?? 0) + 0.05);
}

/**
 * Fill and text of a tile. The hue says good, bad or neither, the depth says how large the effect
 * is among its level; the fill is made lighter until its text reaches 4.5:1.
 */
export function tileColors(
  tone: Tone,
  effect: number,
  ratio: number,
): { fill: string; text: string } {
  if (effect === 0) return { fill: color.surfaceSunken, text: color.ink };
  const hue = {
    positive: color.positive,
    negative: color.negative,
    neutral: effect > 0 ? color.accent : color.inkMuted,
  }[tone];
  let depth = 0.2 + 0.8 * Math.sqrt(Math.min(1, ratio));
  for (;;) {
    const fill = mix(color.surface, hue, depth);
    const [ink, white] = [contrast(fill, color.ink), contrast(fill, color.surface)];
    if (ink >= 4.5 || white >= 4.5 || depth <= 0.1) {
      return { fill, text: white >= ink ? color.surface : color.ink };
    }
    depth -= 0.05;
  }
}

/** Sign and arrow of an effect, as short as the tile allows. */
export function effectText(value: number, unit: string): string {
  const text = changeByUnit(value, unit, { compact: true });
  return /[1-9]/.test(text) ? `${arrow(value)} ${text}` : text;
}

/**
 * The hierarchy of the response as a treemap: total, factor, then the dimensions in the order of
 * the request. Segments of size 0 (entrants) have no area and no tile; the table and all sums keep them.
 */
export function buildTiles(data: ConcentrationResponse, meta: MetaSchema): Tile | null {
  const drawn = data.nodes.filter((n) => n.size.value > 0);
  const root = drawn.find((n) => n.parent === null);
  if (!root) return null;
  const scale = Math.max(Math.abs(root.base.value), Math.abs(root.comparison.value), 1);
  const nothing = 1e-9 * scale;

  const depth = new Map<string, number>();
  for (const n of drawn) depth.set(n.id, n.parent === null ? 0 : (depth.get(n.parent) ?? 0) + 1);
  const largest = new Map<number, number>();
  for (const n of drawn) {
    const d = depth.get(n.id) ?? 0;
    largest.set(d, Math.max(largest.get(d) ?? 0, Math.abs(n.effect.value)));
  }

  const tiles = new Map<string, Tile>();
  for (const n of drawn) {
    const tone = effectTone(meta, data.metric_id, n.factor, n.effect.value, nothing);
    const top = largest.get(depth.get(n.id) ?? 0) ?? 0;
    const { fill, text } = tileColors(
      tone,
      n.effect.value,
      top > 0 ? Math.abs(n.effect.value) / top : 0,
    );
    const parent = n.parent === null ? undefined : tiles.get(n.parent);
    const tile: Tile = {
      id: n.id,
      parent: n.parent,
      name: n.label,
      value: n.size.value,
      level: n.level,
      factor: n.factor,
      dimension: n.dimension,
      path: n.path,
      trail: n.parent === null ? [] : [...(parent?.trail ?? []), n.label],
      base: n.base.value,
      comparison: n.comparison.value,
      effect: n.effect.value,
      share: n.share?.value ?? null,
      tone,
      itemStyle: { color: fill },
      label: { color: text },
    };
    tiles.set(n.id, tile);
    if (parent) (parent.children ??= []).push(tile);
  }
  for (const tile of tiles.values()) {
    if (tile.level !== "total") tile.children?.sort((a, b) => b.value - a.value);
  }
  return tiles.get(root.id) ?? null;
}

/** Every tile by id. */
export function indexTiles(root: Tile): Map<string, Tile> {
  const out = new Map<string, Tile>();
  const visit = (t: Tile) => {
    out.set(t.id, t);
    t.children?.forEach(visit);
  };
  visit(root);
  return out;
}

/** The tiles from the total down to `id`. */
export function tilePath(tiles: Map<string, Tile>, id: string): Tile[] {
  const out: Tile[] = [];
  for (let t = tiles.get(id); t; t = t.parent === null ? undefined : tiles.get(t.parent)) {
    out.unshift(t);
  }
  return out;
}

/**
 * A tile in a link: its factor and the values below it, not its id. An id counts positions, so on
 * new data or under a filter the same id is another segment. The total needs no text.
 */
export function encodeFocus(tile: Tile): string | undefined {
  if (tile.factor === null) return undefined;
  const path = Object.entries(tile.path);
  return path.length > 0 ? `${tile.factor}:${JSON.stringify(tile.path)}` : tile.factor;
}

/** The tile a link names; the total when it is not in this answer. */
export function findFocus(root: Tile, tiles: Map<string, Tile>, text: string | undefined): Tile {
  if (!text) return root;
  return [...tiles.values()].find((t) => encodeFocus(t) === text && t.children?.length) ?? root;
}

/** Levels of the hierarchy that one view draws below the tile in focus. */
const LEVELS_SHOWN = 2;

/**
 * What the treemap draws when `focus` is zoomed to: its children and theirs. Deeper levels are
 * cut off, so that a tile never holds more than one level of smaller ones.
 */
export function shownTiles(focus: Tile): Tile[] {
  const cut = (t: Tile, levels: number): Tile => {
    const { children, ...rest } = t;
    return children && levels > 1
      ? { ...rest, children: children.map((c) => cut(c, levels - 1)) }
      : rest;
  };
  return (focus.children ?? []).map((c) => cut(c, LEVELS_SHOWN));
}

/** The tiles that `shownTiles` draws, flat, in reading order. */
export function visibleTiles(focus: Tile): Tile[] {
  const out: Tile[] = [];
  const visit = (t: Tile) => {
    out.push(t);
    t.children?.forEach(visit);
  };
  shownTiles(focus).forEach(visit);
  return out;
}

export const tileTooltip = (tile: Tile, data: ConcentrationResponse): ChartTooltipProps => ({
  title: tile.name,
  subtitle: tile.trail.length > 1 ? tile.trail.slice(0, -1).join(" › ") : undefined,
  rows: [
    {
      label: "Effect",
      value: byUnit(tile.effect, data.unit, { signed: true }),
      tone: tile.tone === "neutral" ? undefined : tile.tone,
    },
    { label: "Share of the movement", value: tile.share === null ? "n/m" : percent(tile.share) },
    { label: "Base", value: byUnit(tile.base, data.unit) },
    { label: "Comparison", value: byUnit(tile.comparison, data.unit) },
  ],
});

export function treemapOption(
  focus: Tile,
  data: ConcentrationResponse,
  meta: MetaSchema,
): ChartOption {
  const unit = data.unit;
  const level: NonNullable<TreemapSeriesOption["levels"]>[number] = {
    itemStyle: { borderColor: color.surface, borderWidth: 2, gapWidth: 2 },
    label: {
      show: true,
      position: "insideTopLeft",
      fontSize: 12,
      formatter: (p) => {
        const tile = p.data as Tile | undefined;
        return tile?.id ? `${tile.name}\n${effectText(tile.effect, unit)}` : "";
      },
    },
    upperLabel: {
      show: true,
      height: 24,
      position: "insideLeft",
      fontSize: 12,
      fontWeight: 600,
      color: color.ink,
      formatter: (p) => {
        const tile = p.data as Tile | undefined;
        if (!tile?.id) return "";
        const where = tile.dimension ? `${dimensionLabel(meta, tile.dimension)} ` : "";
        return `${where}${tile.name}  ${effectText(tile.effect, unit)}`;
      },
    },
  };
  return {
    tooltip: {
      trigger: "item",
      formatter: (params) => {
        const item = Array.isArray(params) ? params[0] : params;
        const tile = item?.data as Tile | undefined;
        return tile ? tooltipHtml(tileTooltip(tile, data)) : "";
      },
    },
    series: [
      {
        type: "treemap",
        // The order is ours: factors as the metric lists them, segments by size.
        sort: false,
        data: shownTiles(focus),
        roam: false,
        // Zooming is ours, so that a tile without smaller ones is selected and not zoomed into.
        nodeClick: false,
        breadcrumb: { show: false },
        cursor: "pointer",
        top: 0,
        bottom: 0,
        left: 0,
        right: 0,
        squareRatio: 1,
        levels: Array.from({ length: LEVELS_SHOWN + 1 }, () => level),
      },
    ],
  };
}

export interface NodeRow {
  node: ConcentrationNode;
  /** Names from the factor down to the node; empty for the total. */
  trail: string[];
  /** A node without area is not in the treemap. */
  drawn: boolean;
}

/** Every node of the response, drawn or not, for the table. */
export function nodeRows(data: ConcentrationResponse): NodeRow[] {
  const trails = new Map<string, string[]>();
  return data.nodes.map((node) => {
    const parent = node.parent === null ? [] : (trails.get(node.parent) ?? []);
    const trail = node.parent === null ? [] : [...parent, node.label];
    trails.set(node.id, trail);
    return { node, trail, drawn: node.size.value > 0 };
  });
}
