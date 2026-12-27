/**
 * The title of the Explain drawer in words (audit A2-03). The API names some numbers by their
 * address inside the answer, such as `Backtest: elasticity.0.ci95_low`. The page knows the answer
 * and the schema, so it can say what the number is: `Elasticity of <value>, 95% interval, lower
 * bound`. Pure: no React and no requests.
 */
import type { ExplainResponse, MetaSchema } from "@/api/types";
import { date, exactPercent, month, percent, period } from "@/lib/format";
import {
  dimensionLabel,
  metricLabel,
  segmentLabel as segmentText,
  valueLabel,
} from "@/state/appContext";
import { parseLevers } from "@/state/urlState";

type Row = Record<string, unknown>;
const isRow = (v: unknown): v is Row => typeof v === "object" && v !== null && !Array.isArray(v);

/** The records around a number in an answer, the innermost first; empty when it is not there. */
export function recordsOf(answer: unknown, key: string): Row[] {
  if (Array.isArray(answer)) {
    for (const item of answer) {
      const found = recordsOf(item, key);
      if (found.length > 0) return found;
    }
    return [];
  }
  if (!isRow(answer)) return [];
  if (answer["explain_key"] === key) return [answer];
  for (const value of Object.values(answer)) {
    if (typeof value !== "object" || value === null) continue;
    const found = recordsOf(value, key);
    if (found.length > 0) return [...found, answer];
  }
  return [];
}

/** `change_pct` → `change pct`: the last resort for a name that is not in the lists below. */
const words = (id: string) => id.replaceAll(/[._]+/gu, " ").trim();
const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

const LOW = "lower bound";
const HIGH = "upper bound";

const MEASURE: Record<string, string> = {
  base: "value in P0",
  comparison: "value in P1",
  change: "change",
  change_pct: "relative change",
  entry_exit: "entry/exit effect",
  residual: "residual",
  rel_residual: "relative residual",
  spread: "order spread",
  // Concentration
  gross: "gross movement",
  hhi: "HHI",
  hhi_floor: "lowest possible HHI",
  excess: "HHI above its floor",
  effective: "effective number of segments",
  top_count: "number of leading segments",
  top_share: "share of the leading segments in the movement",
  top_size_share: "share of the leading segments in the size",
  // Backtest
  predicted: "forecast",
  actual: "actual",
  error: "error of the forecast",
  wape: "WAPE",
  wape_cells: "WAPE by segment and month",
  bias: "bias",
  months_inside: "months inside the interval",
  months_expected: "months expected inside the interval",
  // Rules and rows
  rows: "rows",
  rows_in: "rows received",
  rows_ok: "rows that passed",
  rows_warned: "rows that passed with a warning",
  rows_quarantined: "rows in quarantine",
  rows_counted: "rows that count in the measure",
  rows_valued: "rows with a usable amount",
  rows_unvalued: "rows without a usable amount",
  carried: "amount written in the rows",
  phantom: "phantom amount",
  value: "amount",
  health: "Health Score",
  // Audit
  pit: "PIT (Truth)",
  naive: "naive",
  difference: "distortion",
  relative: "relative distortion",
  quantity: "valued quantity",
  bookings: "records",
  unmatched: "quantity without a version",
  moved: "moved between segments",
};
const measure = (id: string) => MEASURE[id] ?? words(id);

const GOAL: Record<string, string> = {
  target: "Target change",
  baseline: "Baseline of the target",
  value: "Exact lever value",
  achieved: "Change at the exact lever value",
  value_on_step: "Nearest slider step",
  achieved_on_step: "Change on the nearest slider step",
  range_low: "Lower slider limit",
  range_high: "Upper slider limit",
  observed_low: "Lowest change seen in history",
  observed_high: "Highest change seen in history",
  cells: "Segment-months of the lever",
  cells_capped: "Segment-months at the ceiling",
  reachable_low: "Lowest change within reach",
  reachable_low_at: "Lever value of the lowest change",
  reachable_high: "Highest change within reach",
  reachable_high_at: "Lever value of the highest change",
};

const CEILING = "Ceiling of the model";

interface Scene {
  meta: MetaSchema | undefined;
  /** The innermost record that has the field. */
  find: (...fields: string[]) => Row | undefined;
}

const text = (row: Row | undefined, field: string): string | undefined =>
  typeof row?.[field] === "string" ? row[field] : undefined;

/** Name of a metric, a factor or a KPI; an unknown id in plain words. */
function named({ meta }: Scene, id: string): string {
  if (!meta) return capital(words(id));
  const label = metricLabel(meta, id);
  if (label !== id) return label;
  return meta.factors.find((f) => f.id === id)?.label ?? capital(measure(id));
}

/** A value of any dimension by its display name. */
function valueName({ meta }: Scene, value: string): string {
  const owner = meta?.dimensions.find((d) => d.values.includes(value));
  return meta && owner ? valueLabel(meta, owner.id, value) : value;
}

/** A lever and the value it works on, without the Δ of its label: `<lever> <value>`. */
function leverName(scene: Scene, lever: string, key: string): string {
  const label = scene.meta?.whatif?.levers.find((l) => l.id === lever)?.label ?? words(lever);
  const plain = capital(label.replace(/\s*Δ$/u, ""));
  return key === "*" ? plain : `${plain} ${valueName(scene, key)}`;
}

function leverOf(scene: Scene, index: string): string {
  const row = scene.find("lever", "key");
  const [lever, key] = [text(row, "lever"), text(row, "key")];
  return lever && key ? leverName(scene, lever, key) : `Lever ${Number(index) + 1}`;
}

function groupOf(scene: Scene, index: string): string {
  const group = text(scene.find("group"), "group");
  return group ? valueName(scene, group) : `group ${Number(index) + 1}`;
}

/** The segment of a record, under either of the two names the API uses. */
function segmentOf(scene: Scene, field: "segment" | "key"): string | undefined {
  const value = scene.find(field)?.[field];
  return scene.meta && isRow(value)
    ? segmentText(scene.meta, value as Record<string, string>)
    : undefined;
}

function monthOf(scene: Scene, index: string): string {
  const day = text(scene.find("month"), "month");
  return day ? month(day) : `month ${Number(index) + 1}`;
}

/** A quantile as the edge of its interval: 0.025 is the lower bound of the 95% interval. */
function quantile(p: string): string {
  const share = Number(p);
  if (share === 0.5) return "median";
  const coverage = percent(Math.abs(1 - 2 * share), { digits: 0 });
  return `${coverage} interval, ${share < 0.5 ? LOW : HIGH}`;
}

const interval = (level: string, side: string) =>
  `${percent(Number(level) > 1 ? Number(level) / 100 : Number(level), { digits: 0 })} interval, ${side === "low" ? LOW : HIGH}`;

type Rule = [RegExp, (scene: Scene, ...parts: string[]) => string];

const ELASTICITY: Rule[] = [
  [/^elasticity\.(\d+)\.estimate$/u, (s, i = "") => `Elasticity of ${groupOf(s, i)}`],
  [/^elasticity\.(\d+)\.hindsight$/u, (s, i = "") => `Elasticity of ${groupOf(s, i)} in hindsight`],
  [
    /^elasticity\.(\d+)\.se$/u,
    (s, i = "") => `Elasticity of ${groupOf(s, i)}, standard error of the estimate`,
  ],
  [
    /^elasticity\.(\d+)\.(ci|ci95|hindsight)_(low|high)$/u,
    (s, i = "", what = "", side = "") =>
      `Elasticity of ${groupOf(s, i)}${what === "hindsight" ? " in hindsight" : ""}, ${interval("0.95", side)}`,
  ],
];

const RULES: Record<string, Rule[]> = {
  whatif: [
    [/^u_cap$/u, () => CEILING],
    [/^(\w+)\.baseline$/u, (s, m = "") => `${named(s, m)}, baseline`],
    [/^(\w+)\.point$/u, (s, m = "") => `Δ ${named(s, m)}, point estimate`],
    [/^(\w+)\.mean$/u, (s, m = "") => `Δ ${named(s, m)}, mean of the simulation`],
    [/^(\w+)\.median$/u, (s, m = "") => `Expected Δ ${named(s, m)}`],
    [/^(\w+)\.prob$/u, (s, m = "") => `Probability that ${named(s, m)} grows`],
    [/^(\w+)\.q\.([\d.]+)$/u, (s, m = "", p = "") => `Δ ${named(s, m)}, ${quantile(p)}`],
    [
      /^(\w+)\.ci([\d.]+)\.(low|high)$/u,
      (s, m = "", level = "", side = "") => `Δ ${named(s, m)}, ${interval(level, side)}`,
    ],
    [
      /^fan\.(\w+)\.(\d+)\.baseline$/u,
      (s, m = "", i = "") => `${named(s, m)}, ${monthOf(s, i)}: baseline`,
    ],
    [
      /^fan\.(\w+)\.(\d+)\.prob$/u,
      (s, m = "", i = "") => `Probability that ${named(s, m)} grows, ${monthOf(s, i)}`,
    ],
    [
      /^fan\.(\w+)\.(\d+)\.(level|change)\.([\d.]+)$/u,
      (s, m = "", i = "", what = "", p = "") =>
        `${what === "change" ? "Δ " : ""}${named(s, m)}, ${monthOf(s, i)}: ${quantile(p)}`,
    ],
    [
      /^tornado\.(\d+)\.(\w+)_(low|high)$/u,
      (s, i = "", m = "", side = "") =>
        `Δ ${named(s, m)} with ${leverOf(s, i)} ${side === "low" ? "lowered" : "raised"} alone`,
    ],
    [/^extrap\.(\d+)\.value$/u, (s, i = "") => `${leverOf(s, i)}: value of the lever`],
    [
      /^extrap\.(\d+)\.(low|high)$/u,
      (s, i = "", side = "") =>
        `${leverOf(s, i)}: ${side === "low" ? "lowest" : "highest"} change seen in history`,
    ],
    ...ELASTICITY,
    [/^robust\.(\d+)\.price$/u, (s, i = "") => `Rate change of ${groupOf(s, i)}`],
    [/^robust\.(\d+)\.effect$/u, (s, i = "") => `Effect of the rate change of ${groupOf(s, i)}`],
    [
      /^robust\.(\d+)\.break_even\.\d+$/u,
      (s, i = "") => `Break-even elasticity of ${groupOf(s, i)}`,
    ],
    [
      /^robust\.(\d+)\.margin_se$/u,
      (s, i = "") => `Standard errors to the break-even of ${groupOf(s, i)}`,
    ],
  ],
  backtest: [
    [
      /^(\w+)\.month\.(\d{4}-\d\d)\.(low|high)$/u,
      (s, m = "", at = "", side = "") =>
        `${named(s, m)}, ${month(`${at}-01`)}: ${interval("0.9", side)}`,
    ],
    [
      /^(\w+)\.month\.(\d{4}-\d\d)\.(\w+)$/u,
      (s, m = "", at = "", what = "") => `${named(s, m)}, ${month(`${at}-01`)}: ${measure(what)}`,
    ],
    [
      /^(\w+)\.fx\.(\w+)$/u,
      (s, m = "", term = "") =>
        `Error of the ${named(s, m)} forecast: ${text(s.find("label"), "label") ?? words(term)}`,
    ],
    [/^lever\.(\d+)\.value$/u, (s, i = "") => `${leverOf(s, i)}: replayed change`],
    ...ELASTICITY,
    [
      /^group\.(\d+)\.(\w+)$/u,
      (s, i = "", what = "") => `${capital(groupOf(s, i))}: ${measure(what)}`,
    ],
    [/^(\w+)\.base$/u, (s, m = "") => `${named(s, m)} in the base period`],
    [/^(\w+)\.residual$/u, (s, m = "") => `${named(s, m)}: unexplained part of the error`],
    [/^(\w+)\.(\w+)$/u, (s, m = "", what = "") => `${named(s, m)}: ${measure(what)}`],
  ],
  goal: [
    [/^u_cap$/u, () => CEILING],
    [/^(\w+)$/u, (_s, what = "") => GOAL[what] ?? capital(words(what))],
  ],
  surface: [
    [
      /^([xy])\.(\d+)$/u,
      (s, axis = "") => `${axisName(s, axis)}: value of the ${AXIS[axis] ?? ""} axis`,
    ],
    [
      /^cell\.(\d+)\.(\d+)\.(\w+)$/u,
      (s, iy = "", ix = "", m = "") => {
        const [x, y] = [axisValue(s, "x", ix), axisValue(s, "y", iy)];
        const at = x && y ? ` at ${x}, ${y}` : ", one cell of the map";
        return `Δ ${named(s, m)}${at}`;
      },
    ],
    [
      /^line\.(\w+)\.\d+\.([xy])[01]$/u,
      (s, m = "", axis = "") => `Break-even line of ${named(s, m)}: ${axisName(s, axis)}`,
    ],
  ],
  blast: [
    [
      /^rule\.(\w+)\.(\w+)$/u,
      (s, code = "", what = "") => `${ruleName(s, code)}: ${measure(what)}`,
    ],
    [/^total\.(\w+)$/u, (_s, what = "") => `All rules that are off: ${measure(what)}`],
    [/^health\.now$/u, () => "Health Score now"],
    [/^health\.open$/u, () => "Health Score with the rules off"],
    [/^health\.change$/u, () => "Change of the Health Score with the rules off"],
    [/^health\.sla$/u, () => "Target of the Health Score"],
    [
      /^node\.(.+)\.(rows|value)$/u,
      (s, id = "", what = "") => {
        const label = id.startsWith("metric.") ? named(s, id.slice("metric.".length)) : id;
        const subject = id.startsWith("metric.") ? label : `Table ${label}`;
        return `${subject}: ${what === "rows" ? "extra rows" : "phantom amount"}`;
      },
    ],
    [
      /^metric\.(\w+)\.(base|value|share)$/u,
      (s, m = "", what = "") =>
        `${named(s, m)}: ${{ base: "value over the complete months", value: "phantom amount" }[what] ?? "phantom amount as a share of the value"}`,
    ],
  ],
  dq: [
    [
      /^batch\.(\d+)\.(\w+)$/u,
      (s, i = "", what = "") =>
        `Batch ${text(s.find("batch_id"), "batch_id") ?? Number(i) + 1}: ${measure(what)}`,
    ],
    [/^sel\.(\w+)$/u, (_s, what = "") => capital(measure(what))],
    [/^sla$/u, () => "Target of the Health Score"],
    [/^link\.in(\.share)?$/u, (_s, share) => `Rows received${share ? ", share of all rows" : ""}`],
    [
      /^link\.ok(\.share)?$/u,
      (_s, share) => `Rows that passed${share ? ", share of all rows" : ""}`,
    ],
    [
      /^(?:link|rule)\.(\w+?)(\.share)?$/u,
      (s, code = "", share) =>
        `${ruleName(s, code)}: rows found${share ? ", share of all rows" : ""}`,
    ],
    [/^alerts\.negative$/u, () => "Segment-months below zero"],
    [/^alerts\.cells$/u, () => "All segment-months"],
  ],
  pit: [
    [/^total\.(\w+)$/u, (_s, what = "") => capital(measure(what))],
    [
      /^component\.(\w+)\.(\w+)$/u,
      (s, id = "", what = "") =>
        `${text(s.find("label"), "label") ?? capital(words(id))}: ${measure(what)}`,
    ],
    [
      /^key\.(\w+)\.(\d+)\.(\w+)$/u,
      (s, dimension = "", i = "", what = "") => {
        const name = s.meta ? dimensionLabel(s.meta, dimension) : capital(words(dimension));
        // The innermost record is the number itself, with a `value` of its own.
        const value = s.find("value", "pit")?.["value"];
        const shown = typeof value === "string" ? valueName(s, value) : String(Number(i) + 1);
        return `${name} ${shown}: ${measure(what)}`;
      },
    ],
    [
      /^month\.(\d+)\.(\w+)$/u,
      (s, i = "", what = "") => `${capital(monthOf(s, i))}: ${measure(what)}`,
    ],
    [
      /^top\.(\d+)\.(\w+)$/u,
      (s, i = "", what = "") =>
        `${segmentOf(s, "key") ?? "Segment"}, ${monthOf(s, i)}: ${measure(what)}`,
    ],
    [
      /^version\.(\d+)\.rate\.(\w+)$/u,
      (s, i = "", id = "") => {
        const label = text(s.find("label", "unit"), "label") ?? capital(words(id));
        return `${label}: ${versionOf(s, i)}`;
      },
    ],
    [
      /^version\.(\d+)\.(\w+)$/u,
      (s, i = "", what = "") => `${capital(versionOf(s, i))}: ${measure(what)}`,
    ],
    [
      /^move\.(\d+)\.(\w+)$/u,
      (s, i = "", what = "") =>
        `Moved record ${text(s.find("entity"), "entity") ?? Number(i) + 1}: ${measure(what)}`,
    ],
  ],
  overview: [
    [/^headline\.change$/u, (s) => `Change of ${mainMetric(s)}`],
    [/^headline\.pct$/u, (s) => `Relative change of ${mainMetric(s)}`],
    [/^headline\.top_change$/u, (s) => `Largest drop: ${segmentOf(s, "segment") ?? "one segment"}`],
    [
      /^headline\.top_effect$/u,
      (s) =>
        `Largest drop, ${segmentOf(s, "segment") ?? "one segment"}: effect of ${text(s.find("factor_label"), "factor_label") ?? "its main factor"}`,
    ],
    [/^kpi\.(\w+)\.(\w+)$/u, (s, id = "", what = "") => `${named(s, id)}: ${measure(what)}`],
    [
      /^spark\.(\w+)\.(\d+)$/u,
      (s, id = "", i = "") => {
        const day = text(s.find("date"), "date");
        return `${named(s, id)} ${day ? `on ${date(day)}` : `on day ${Number(i) + 1} of P1`}`;
      },
    ],
    [
      /^week\.(\d+)\.(base|comparison)$/u,
      (s, i = "", side = "") =>
        `${mainMetric(s)} in week ${Number(i) + 1} of ${side === "base" ? "P0" : "P1"}`,
    ],
    [
      /^matrix\.\d+\.(x|y|size|share)$/u,
      (s, what = "") => {
        const segment = segmentOf(s, "segment") ?? "One segment";
        const kpi = text(s.find("x_kpi"), what === "share" ? "size_kpi" : `${what}_kpi`);
        const label = kpi ? named(s, kpi) : "value on the axis";
        return `${segment}: ${what === "share" ? `share of ${label}` : label}`;
      },
    ],
    [
      /^threshold\.(x|y)$/u,
      (s, what = "") => {
        const kpi = text(s.find("x_kpi"), `${what}_kpi`);
        return `Median ${kpi ? named(s, kpi) : "of the axis"} of the shown segments`;
      },
    ],
  ],
};

const AXIS: Record<string, string> = { x: "horizontal", y: "vertical" };

function ruleName(scene: Scene, code: string): string {
  const catalogue = scene.find("rules")?.["rules"];
  const known: unknown[] = Array.isArray(catalogue) ? catalogue : [];
  const row = [scene.find("code", "title"), ...known].filter(isRow).find((r) => r["code"] === code);
  const title = text(row, "title");
  return title ? `${title} (${code})` : `Rule ${code}`;
}

function versionOf(scene: Scene, index: string): string {
  const row = scene.find("version", "valid_from");
  const number = typeof row?.["version"] === "number" ? row["version"] : Number(index) + 1;
  const segment = segmentOf(scene, "key");
  return `version ${number}${segment ? ` of ${segment}` : ""}`;
}

/** The metric of an answer about one metric. */
const mainMetric = (scene: Scene) =>
  text(scene.find("metric_label"), "metric_label") ?? "the metric";

function axisRow(scene: Scene, axis: string): Row | undefined {
  const row = scene.find("cells", "contours")?.[axis];
  return isRow(row) ? row : undefined;
}

function axisName(scene: Scene, axis: string): string {
  const row = axisRow(scene, axis);
  const [lever, key] = [text(row, "lever"), text(row, "key")];
  return lever && key ? leverName(scene, lever, key) : `${capital(AXIS[axis] ?? "")} lever`;
}

function axisValue(scene: Scene, axis: string, index: string): string | null {
  const values = axisRow(scene, axis)?.["values"];
  const num: unknown = Array.isArray(values) ? values[Number(index)] : undefined;
  if (!isRow(num) || typeof num["value"] !== "number") return null;
  return `${axisName(scene, axis)} ${exactPercent(num["value"], { signed: true })}`;
}

/** The end of a title that the API built from an id: `<subject>: fx.<factor>`, `<subject>: base`. */
function ending(scene: Scene, title: string): string {
  const at = title.lastIndexOf(": ");
  if (at < 0) return title;
  const [subject, tail] = [title.slice(0, at), title.slice(at + 2)];
  const factor = /^fx\.(\w+)$/u.exec(tail)?.[1];
  if (factor) return `${subject}: effect of ${named(scene, factor)}`;
  return `${subject}: ${MEASURE[tail] ?? MEASURE[tail.replaceAll(" ", "_")] ?? tail}`;
}

/** Dates of the API as the pages write them; a range is half-open (A-027). */
const withDates = (title: string) =>
  title.replaceAll(/(\d{4}-\d\d-\d\d)\.\.(\d{4}-\d\d-\d\d)/gu, (_all, from: string, to: string) =>
    period(from, to),
  );

/**
 * What the number is, in words. `records` are those of `recordsOf`; without them the title still
 * names the figure, only with "group 1" in place of the name of the group.
 */
export function humanTitle(
  data: Pick<ExplainResponse, "kind" | "node" | "title">,
  meta?: MetaSchema,
  records: Row[] = [],
): string {
  const scene: Scene = {
    meta,
    find: (...fields) => records.find((row) => fields.every((f) => f in row)),
  };
  const { kind, node, title } = data;
  for (const [pattern, write] of RULES[kind] ?? []) {
    const match = pattern.exec(node);
    if (match) return capital(write(scene, ...match.slice(1)));
  }
  const share = /^share\.(\w+)$/u.exec(node)?.[1];
  if (kind === "decomp" && share) {
    return `${named(scene, share)}: ${title.charAt(0).toLowerCase()}${title.slice(1)}`;
  }
  return withDates(ending(scene, title));
}

/** Answers of a fitted model; the other kinds are arithmetic over the published tables. */
const MODEL = new Set(["whatif", "goal", "surface", "backtest"]);
/** What these answers also carry and the model did not make: history, settings and the axes. */
const GIVEN =
  /(^|\.)(baseline|base|actual|target|cells|observed_low|observed_high|range_low|range_high)$|^(extrap|lever|[xy])\./u;

/** Whether the number is an estimate, to be read with its interval, or a figure of the data. */
export const isEstimate = ({ kind, node }: Pick<ExplainResponse, "kind" | "node">): boolean =>
  MODEL.has(kind) && !GIVEN.test(node);

/** Labels of the inputs that the API gives by id. */
export function humanInput(label: string, meta?: MetaSchema): string {
  const scene: Scene = { meta, find: () => undefined };
  if (label === "u_cap") return CEILING;
  const replayed = /^Replayed (\w+):(.+)$/u.exec(label);
  if (replayed) return `Replayed ${leverName(scene, replayed[1] ?? "", replayed[2] ?? "")}`;
  const elasticity = /^Elasticity (\S+)$/u.exec(label);
  if (elasticity?.[1] && elasticity[1] !== "on") {
    return `Elasticity ${valueName(scene, elasticity[1])}`;
  }
  return label;
}

/** The inputs in words; the levers come as one JSON text and become one value each. */
export function humanInputs(
  inputs: ExplainResponse["inputs"],
  meta?: MetaSchema,
): ExplainResponse["inputs"] {
  const scene: Scene = { meta, find: () => undefined };
  return inputs.flatMap(({ label, value }) => {
    if (label !== "Levers" || typeof value !== "string") {
      return [{ label: humanInput(label, meta), value }];
    }
    const moved = Object.entries(parseLevers(value)).flatMap(([lever, values]) =>
      Object.entries(values).map(([key, change]) => ({
        label: leverName(scene, lever, key),
        value: exactPercent(change, { signed: true }),
      })),
    );
    return moved.length > 0 ? moved : [{ label, value: "none moved" }];
  });
}
