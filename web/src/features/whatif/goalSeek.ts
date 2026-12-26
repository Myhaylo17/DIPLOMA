/** Goal seek (ADR-0024): the request a form describes, and whether an answer still belongs to it. */
import type { OutcomeId } from "@/api/contract";
import type { GoalSeekRequest, GoalSeekResponse, WhatIfResponse } from "@/api/types";
import {
  encodeFilters,
  encodeLevers,
  type Filters,
  type Levers,
  parseFilters,
  parseLevers,
} from "@/state/urlState";
import { tornadoBars } from "./charts";
import { type Axis, type AxisOption, leversWithout, sameAxis } from "./surface";

export type TargetUnit = "percent" | "money";

export interface Goal {
  metric: OutcomeId;
  axis: Axis;
  amount: number;
  unit: TargetUnit;
}

/** The scenario on screen, as the sliders, the filters and the switch show it. */
export interface Scene {
  levers: Levers;
  filters: Filters;
  useElasticity: boolean;
}

/** The number in the field, or `null` while there is none. */
export function parseAmount(text: string): number | null {
  const value = text.trim() === "" ? NaN : Number(text);
  return Number.isFinite(value) ? value : null;
}

/** 2.3 % is 0.023 and not 0.022999999999999996. */
const fraction = (value: number) => Number((value / 100).toPrecision(12));

/**
 * The request in one canonical form: the value of the searched lever is left out, because the
 * search replaces it, and zero levers are left out, because they are the baseline. Two scenes that
 * have the same answer therefore have the same request.
 */
export function goalRequest(goal: Goal, scene: Scene): GoalSeekRequest {
  return {
    metric: goal.metric,
    lever: goal.axis.lever,
    key: goal.axis.key,
    ...(goal.unit === "percent"
      ? { target_delta_pct: fraction(goal.amount) }
      : { target_delta: goal.amount }),
    levers: parseLevers(encodeLevers(leversWithout(scene.levers, [goal.axis]))),
    filters: parseFilters(encodeFilters(scene.filters) ?? null) ?? {},
    use_elasticity: scene.useElasticity,
  };
}

export const sameRequest = (a: GoalSeekRequest | null, b: GoalSeekRequest | null): boolean =>
  a !== null && b !== null && JSON.stringify(a) === JSON.stringify(b);

/**
 * The lever the form starts with: the one that moves the outcome most among those whose bar the
 * API does not mark as unmeasured, so that the first try can have an answer.
 */
export function defaultLever(
  options: AxisOption[],
  data: WhatIfResponse,
  metric: OutcomeId,
): AxisOption | undefined {
  const strongest = tornadoBars(data, metric, (_lever, key) => key)
    .filter((b) => !b.row.unmeasured)
    .flatMap((b) => options.find((o) => sameAxis(o, b.row)) ?? []);
  return strongest[0] ?? options[0];
}

/**
 * Whether what "Apply" sets lies outside the price changes seen in history. The API judges the
 * exact value; the slider step next to it can lie just outside, by the same limits.
 */
export function isExtrapolated(answer: GoalSeekResponse): boolean {
  const { observed_low: low, observed_high: high, value_on_step: step } = answer;
  const outside = low && high && step && (step.value < low.value || step.value > high.value);
  return answer.extrapolation || Boolean(outside);
}

/** The sliders already stand where "Apply" would set them. */
export const isApplied = (answer: GoalSeekResponse, levers: Levers): boolean =>
  answer.levers_on_step !== null && encodeLevers(answer.levers_on_step) === encodeLevers(levers);
