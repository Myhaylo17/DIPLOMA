/** Pure rules of the DQ blast radius: the selection in the link and the text of node badges. */
import type { BlastEdge, BlastMetric, BlastNode, BlastResult } from "@/api/types";
import { arrow, byUnit, number, percent } from "@/lib/format";

export type Status = BlastNode["status"];
export type Effect = BlastMetric["effect"];

/** Codes of a link, without blanks and repeats; the order is the link's. */
export function parseRules(text: string | undefined): string[] {
  if (!text) return [];
  return [
    ...new Set(
      text
        .split(",")
        .map((c) => c.trim())
        .filter(Boolean),
    ),
  ];
}

/** The link value of a selection: catalogue order, `undefined` when nothing is on. */
export function encodeRules(
  catalogue: readonly string[],
  picked: Iterable<string>,
): string | undefined {
  const on = new Set(picked);
  const text = catalogue.filter((code) => on.has(code)).join(",");
  return text === "" ? undefined : text;
}

export const unknownRules = (catalogue: readonly string[], codes: readonly string[]): string[] =>
  codes.filter((c) => !catalogue.includes(c));

/** What a node looks like with the selected rules off. */
export interface Badge {
  text: string;
  /** Direction of the amount, for the arrow; `null` when the size is unknown or not a change. */
  sign: number | null;
}

const MONEY = { compact: true } as const;
const COUNT = { digits: 0 } as const;

const signed = (value: number, text: string): string => `${arrow(value)} ${text}`;

/** The metric behind a lineage node (`metric.<id>`), when there is one. */
export const metricOf = (
  metrics: readonly BlastMetric[],
  node: BlastNode,
): BlastMetric | undefined => metrics.find((m) => node.id === `metric.${m.id}`);

/**
 * The line a node shows: the direction by an arrow, the amount always called phantom and the
 * rows that stop being held back called quarantined. Partial effects say "part": the amount is
 * only one term of the metric. A node whose size is not known says so; an unaffected one has no line.
 */
export function badgeOf(
  node: BlastNode,
  metric: BlastMetric | undefined,
  selected: number,
): Badge | null {
  if (node.status === "unaffected") return null;
  if (node.status === "origin") {
    return { text: `${selected} ${selected === 1 ? "rule" : "rules"} off`, sign: null };
  }
  const phantom = (value: number, part: boolean): string =>
    `${part ? "part " : ""}phantom ${byUnit(Math.abs(value), "money", MONEY)}`;
  if (metric?.value && (metric.effect === "direct" || metric.effect === "partial")) {
    // One term of a metric has no share of its own that fits the box; the table gives it.
    const part = metric.effect === "partial";
    const share = metric.share && !part ? ` · ${percent(Math.abs(metric.share.value))}` : "";
    return {
      text: `${signed(metric.value.value, phantom(metric.value.value, part))}${share}`,
      sign: metric.value.value,
    };
  }
  if (node.rows) {
    const count = number(Math.abs(node.rows.value), COUNT);
    return {
      text: signed(
        node.rows.value,
        node.rows.value < 0 ? `${count} fewer quarantined` : `${count} rows`,
      ),
      sign: node.rows.value,
    };
  }
  if (node.value) {
    return {
      text: signed(node.value.value, phantom(node.value.value, node.partial)),
      sign: node.value.value,
    };
  }
  return { text: "size not known", sign: null };
}

/** Words for the status of a node, for screen readers and the table. */
export const STATUS_WORDS: Record<Status, string> = {
  origin: "Gate",
  quantified: "Size known",
  reached: "Reached, size not known",
  unaffected: "Not affected",
};

export const EFFECT_WORDS: Record<Effect, string> = {
  direct: "Amount enters it",
  partial: "Amount is one term",
  reached: "Moves, size not known",
  unaffected: "Not affected",
};

/**
 * How the amount of the selected rules stands: a profile without an amount, rows that count but
 * have no usable one, records that do not count in the KPI at all (a sum of 0), or a sum.
 */
export type Phantom = "amount" | "zero" | "none" | "unmeasured";

export function phantomCase(totals: BlastResult["totals"], measure: string | null): Phantom {
  if (measure === null) return "unmeasured";
  if (totals.phantom === null) return "none";
  if (totals.phantom.value !== 0) return "amount";
  if (totals.rows_counted?.value === 0) return "zero";
  // Some rows count but cannot be valued: the 0 is only that of the rows that can.
  return (totals.rows_unvalued?.value ?? 0) > 0 ? "none" : "amount";
}

/** The edges the rows travel along, as `source>target`. */
export const spreadOf = (edges: readonly BlastEdge[]): Set<string> =>
  new Set(edges.filter((e) => e.affected).map((e) => `${e.source}>${e.target}`));
