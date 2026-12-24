import type { Simulation } from "@/api/queries";
import type { MetaSchema } from "@/api/types";
import { valueLabel } from "@/state/appContext";
import { encodeLevers } from "@/state/urlState";
import { elasticityDimension } from "./RobustnessPanel";

export const UNMEASURED_COVERAGE = "The interval does not cover this.";

const list = new Intl.ListFormat("en", { style: "long", type: "conjunction" });

/**
 * The part of the price effect that rests on groups whose reaction the data do not show. It speaks
 * of the price effect only: demand, fleet and cost levers are not in it (ADR-0021). Nothing is said
 * without a field in the answer or without moved levers.
 */
export function unmeasuredStatement(meta: MetaSchema, data: Simulation): string | null {
  const { unmeasured } = data;
  if (!unmeasured || encodeLevers(data.request.levers ?? {}) === undefined) return null;
  const dimension = elasticityDimension(meta, data);
  const groups = list.format(unmeasured.groups.map((g) => valueLabel(meta, dimension, g)));
  return `${unmeasured.leading ? "At least half of" : "Part of"} the price effect rests on ${groups}: the data do not show how their demand reacts to the rate.`;
}
