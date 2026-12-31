/** What the comparison shows, derived from the stored scenarios; no React here. */
import type { OutcomeId } from "@/api/contract";
import type { Num, Scenario } from "@/api/types";

/** At most this many scenarios side by side (KB §6.3). */
export const MAX_PICKED = 3;
export const LETTERS = ["A", "B", "C"] as const;

/** Oldest first; runs saved within the same second keep the order in which they were saved. */
export const byAge = (all: Scenario[]) =>
  [...all].sort((a, b) => a.created_at.localeCompare(b.created_at));

/**
 * The picked scenarios: those named in the link, otherwise the newest ones. Ids that no longer
 * exist are ignored.
 */
export function pickScenarios(all: Scenario[], fromLink: string | undefined): Scenario[] {
  const named = (fromLink ?? "")
    .split(",")
    .flatMap((id) => all.find((s) => s.id === id) ?? [])
    .slice(0, MAX_PICKED);
  return named.length > 0 ? named : byAge(all).slice(-MAX_PICKED);
}

export interface Spread {
  /** Expected change against the baseline of the scenario. */
  median: Num;
  /** 5th and 95th percentile of the change (the 90 % interval). */
  low: Num;
  high: Num;
  /** `null` when every draw gave the same change: then there is no distribution to speak of. */
  probability: Num | null;
  baseline: Num;
}

/** The stored distribution of one outcome, or `null` when the scenario has none. */
export function spreadOf(scenario: Scenario, outcome: OutcomeId): Spread | null {
  const stored = scenario.result?.[outcome];
  const range = stored?.intervals.find((i) => i.coverage === 0.9);
  if (!stored || !range) return null;
  return {
    median: stored.median,
    low: range.low,
    high: range.high,
    probability: stored.uncertain ? stored.probability_positive : null,
    baseline: stored.baseline,
  };
}

/** Every lever and key that any of the scenarios moves, in a stable order. */
export function leverRows(scenarios: Scenario[]): { lever: string; key: string }[] {
  const rows = new Map<string, { lever: string; key: string }>();
  for (const s of scenarios) {
    for (const [lever, values] of Object.entries(s.levers)) {
      for (const key of Object.keys(values)) rows.set(`${lever}\u0000${key}`, { lever, key });
    }
  }
  return [...rows.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([, row]) => row);
}

/** Scenarios simulated for other filters have other baselines. */
export function filtersDiffer(scenarios: Scenario[]): boolean {
  const text = (s: Scenario) =>
    JSON.stringify(
      Object.entries(s.filters)
        .map(([d, v]) => [d, [...v].sort()])
        .sort(),
    );
  return new Set(scenarios.map(text)).size > 1;
}
