/**
 * Field names of the API contract that code has to spell as strings.
 *
 * These are property names of the generated response types (checked by `satisfies`), not labels:
 * what the user reads still comes from the schema. This is the only file the domain-string test
 * skips.
 */
import type { TornadoRow, WhatIfResponse } from "./types";

/** Outcomes of a simulation; `profit` is null for a profile without costs. */
export const OUTCOMES = ["revenue", "profit"] as const satisfies (keyof WhatIfResponse)[];
export type OutcomeId = (typeof OUTCOMES)[number];

export const FAN_FIELD = {
  revenue: "fan_revenue",
  profit: "fan_profit",
} as const satisfies Record<OutcomeId, keyof WhatIfResponse>;

export const TORNADO_FIELDS = {
  revenue: ["revenue_low", "revenue_high"],
  profit: ["profit_low", "profit_high"],
} as const satisfies Record<OutcomeId, readonly [keyof TornadoRow, keyof TornadoRow]>;

/** Zone of all business dates and day boundaries (the API description, ADR on time). */
export const BUSINESS_TZ = "Europe/Kyiv";
