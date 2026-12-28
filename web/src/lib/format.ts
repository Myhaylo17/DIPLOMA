/**
 * The only place that turns numbers and dates into text (money, percent, days, dates).
 * The currency is the active profile's; the shell sets it before anything is drawn.
 *
 * Negative numbers use the true minus sign (U+2212); signed changes carry `+` or `−` so that
 * direction never depends on colour. Dates arrive as ISO `YYYY-MM-DD` business dates and are
 * formatted without a time-zone conversion.
 */
import { BUSINESS_TZ } from "@/api/contract";

const LOCALE = "en-US";
const MINUS = "−";
const NBSP = "\u00a0";
export const EMPTY = "—";

let symbol = "";

/** Sets the sign of money numbers: one profile, one currency. */
export function setCurrency(next: string): void {
  symbol = next;
}

export function currencySymbol(): string {
  return symbol;
}

export type Unit = string | null | undefined;

export interface NumberStyle {
  /** Prefix positive values with `+`. */
  signed?: boolean;
  /** Short form with K / M / B. */
  compact?: boolean;
  /** Fraction digits; every unit has its own default. */
  digits?: number;
}

function plain(value: number, digits: number, minDigits = digits): string {
  return new Intl.NumberFormat(LOCALE, {
    minimumFractionDigits: minDigits,
    maximumFractionDigits: digits,
  }).format(value);
}

/** Adds the sign to a formatted magnitude; a value that rounds to zero has no sign. */
function withSign(value: number, magnitude: string, signed: boolean | undefined): string {
  if (!/[1-9]/.test(magnitude)) return magnitude;
  if (value < 0) return `${MINUS}${magnitude}`;
  return signed ? `+${magnitude}` : magnitude;
}

function compactMagnitude(abs: number, digits: number | undefined): string {
  for (const [limit, suffix] of [
    [1e9, "B"],
    [1e6, "M"],
    [1e3, "K"],
  ] as const) {
    // 999,950 rounds to 1,000.0K, so the next unit starts slightly below its limit.
    if (abs >= limit * 0.99995) {
      const scaled = abs / limit;
      return `${plain(scaled, digits ?? (scaled >= 100 ? 1 : 2))}${suffix}`;
    }
  }
  return plain(abs, digits ?? (abs >= 100 ? 0 : 2));
}

export function number(value: number, style: NumberStyle = {}): string {
  const abs = Math.abs(value);
  const digits = style.digits ?? (Number.isInteger(value) ? 0 : 2);
  return withSign(
    value,
    style.compact ? compactMagnitude(abs, style.digits) : plain(abs, digits),
    style.signed,
  );
}

export function money(value: number, style: NumberStyle = {}): string {
  const abs = Math.abs(value);
  const text = style.compact ? compactMagnitude(abs, style.digits) : plain(abs, style.digits ?? 2);
  const amount = withSign(value, text, style.signed);
  return symbol ? `${amount}${NBSP}${symbol}` : amount;
}

/** A fraction as percent: `0.146` is `14.6%`. */
export function percent(value: number, style: NumberStyle = {}): string {
  return `${withSign(value, plain(Math.abs(value) * 100, style.digits ?? 1), style.signed)}%`;
}

/** A percentage with as many digits (two at most) as it needs, for values a user has set. */
export function exactPercent(value: number, style: Omit<NumberStyle, "digits"> = {}): string {
  const text = String(Number((Math.abs(value) * 100).toFixed(2)));
  return percent(value, { ...style, digits: text.split(".")[1]?.length ?? 0 });
}

/** A share of simulated outcomes: `n` draws cannot show a probability of exactly 0 or 1. */
export function probability(value: number, draws: number): string {
  const least = 1 / draws;
  if (value > 1 - least / 2) return `> ${percent(1 - least)}`;
  if (value < least / 2) return `< ${percent(least)}`;
  return percent(value);
}

/** A difference of two fractions in percentage points. */
export function points(value: number, style: NumberStyle = {}): string {
  const text = plain(Math.abs(value) * 100, style.digits ?? 1);
  return `${withSign(value, text, style.signed ?? true)}${NBSP}pp`;
}

/**
 * Relative change of a value against its base.
 *
 * A percentage against a tiny base reads as noise (+35,940%), so from ten times the base on the
 * ratio is shown (`×360`); against a zero or negative base a percentage has no meaning (`n/m`).
 */
export function relativeChange(change: number | null, base: number | null): string {
  if (change === null || base === null || base <= 0) return "n/m";
  if (change >= 10) return `×${plain(1 + change, 0)}`;
  return percent(change, { signed: true });
}

/** Very small or very large magnitudes, for residuals and spreads. */
export function scientific(value: number): string {
  if (value === 0) return "0";
  const [mantissa = "", exponent = ""] = Math.abs(value).toExponential(1).split("e");
  return `${value < 0 ? MINUS : ""}${mantissa}e${exponent.replace("+", "").replace("-", MINUS)}`;
}

/** The size of a file: `820 bytes`, `1.2 MB`, `2 GB`; a whole number stays whole. */
export function fileSize(bytes: number): string {
  if (bytes < 1024) return `${plain(bytes, 0)} ${bytes === 1 ? "byte" : "bytes"}`;
  const megabytes = bytes / 1024 ** 2;
  if (megabytes < 1) return `${plain(bytes / 1024, 0)} KB`;
  if (megabytes < 1024) return `${plain(megabytes, 1, 0)} MB`;
  return `${plain(megabytes / 1024, 1, 0)} GB`;
}

/** A count with its noun: `1 row`, `1,204 rows`. */
export function count(value: number, one: string, many = `${one}s`): string {
  return `${plain(value, 0)} ${value === 1 ? one : many}`;
}

export function multiplier(value: number): string {
  return `×${plain(value, 2)}`;
}

/**
 * Formats by the unit names of the API: money, share, points (change of a share), days, count,
 * microseconds, elasticity.
 */
export function byUnit(value: number, unit: Unit, style: NumberStyle = {}): string {
  switch (unit) {
    case "money":
      return money(value, style);
    case "share":
      return percent(value, style);
    case "points":
      return points(value, style);
    case "days":
      return `${number(value, { digits: 0, ...style })} days`;
    case "count":
      return number(value, { digits: 0, ...style });
    case "microseconds":
      return `${number(value, { digits: 1, ...style })} µs`;
    case "elasticity":
      return number(value, { digits: 3, ...style });
    default:
      return number(value, style);
  }
}

/** A change of a KPI: percentage points for shares, the unit itself otherwise. */
export function changeByUnit(value: number, unit: Unit, style: NumberStyle = {}): string {
  return unit === "share"
    ? points(value, { signed: true, ...style })
    : byUnit(value, unit, { signed: true, ...style });
}

/** An axis label: as short as the value allows (`9M`, `9.2M`), so that close ticks stay distinct. */
export function tick(value: number, unit: Unit): string {
  const text = byUnit(value, unit, unit === "share" ? { digits: 1 } : { compact: true, digits: 2 });
  return text.replace(/(\.\d*?)0+(?!\d)/, "$1").replace(/\.(?!\d)/, "");
}

const MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ");

interface DateParts {
  y: number;
  m: number;
  d: number;
}

function parts(iso: string): DateParts | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!match) return null;
  return { y: Number(match[1]), m: Number(match[2]), d: Number(match[3]) };
}

export function date(iso: string): string {
  const p = parts(iso);
  return p ? `${p.d} ${MONTHS[p.m - 1] ?? ""} ${p.y}` : iso;
}

export function month(iso: string): string {
  const p = parts(iso);
  return p ? `${MONTHS[p.m - 1] ?? ""} ${p.y}` : iso;
}

/** ISO date shifted by whole days (calendar arithmetic, no time zone involved). */
export function addDays(iso: string, days: number): string {
  const p = parts(iso);
  if (!p) return iso;
  return new Date(Date.UTC(p.y, p.m - 1, p.d + days)).toISOString().slice(0, 10);
}

/** ISO date shifted by whole months, always the first day of the month. */
export function addMonths(iso: string, months: number): string {
  const p = parts(iso);
  if (!p) return iso;
  return new Date(Date.UTC(p.y, p.m - 1 + months, 1)).toISOString().slice(0, 10);
}

/** A residual keeps its sign, except for a float error that rounds to nothing. */
export function residual(value: number, unit: Unit): string {
  return Math.abs(value) < 0.005 ? byUnit(0, unit) : byUnit(value, unit, { signed: true });
}

/** A half-open period `[start, end)` shown with its last day included (A-027). */
export function period(start: string, end: string): string {
  const a = parts(start);
  const b = parts(addDays(end, -1));
  if (!a || !b) return `${start} – ${end}`;
  if (a.d === 1 && addMonths(start, 1) === end) return month(start);
  const tail = `${b.d} ${MONTHS[b.m - 1] ?? ""} ${b.y}`;
  if (a.y !== b.y) return `${date(start)} – ${tail}`;
  if (a.m !== b.m) return `${a.d} ${MONTHS[a.m - 1] ?? ""} – ${tail}`;
  return a.d === b.d ? tail : `${a.d}–${tail}`;
}

const ZONE_NAME = BUSINESS_TZ.split("/").at(-1) ?? "";
const TIMESTAMP = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  timeZone: BUSINESS_TZ,
});

/** A UTC timestamp shown in the business time zone. */
export function timestamp(iso: string): string {
  const t = new Date(iso);
  return Number.isNaN(t.getTime()) ? iso : `${TIMESTAMP.format(t)} ${ZONE_NAME}`;
}

/** Non-colour cue of direction. */
export function arrow(value: number): "▲" | "▼" | "•" {
  if (value > 0) return "▲";
  return value < 0 ? "▼" : "•";
}
