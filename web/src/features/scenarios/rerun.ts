/** Running a stored scenario again on current data: the names it gets, and the retries. No React. */
import { ApiError } from "@/api/client";
import type { Scenario, ScenarioIn } from "@/api/types";

/** `ScenarioIn.name` of the API; a test compares it with docs/openapi.json. */
export const NAME_MAX = 80;
/** Names tried one after the other when a name is taken. */
export const MAX_TRIES = 20;

const RUN = /^(.*) \(run (\d+)\)$/su;

/** The number of the first run to try: 2 for a name without a suffix, else the next one. */
export const firstRun = (name: string): number => {
  const old = RUN.exec(name)?.[2];
  return old === undefined ? 2 : Number(old) + 1;
};

/** `Plan (run 3)`: the base loses its own suffix, and is cut so that the whole name fits. */
export function runName(name: string, run: number): string {
  const base = RUN.exec(name)?.[1] ?? name;
  const suffix = ` (run ${run})`;
  return `${base.slice(0, NAME_MAX - suffix.length).trimEnd()}${suffix}`;
}

export const isNameTaken = (error: unknown): boolean =>
  error instanceof ApiError && error.status === 409 && error.code === "scenario_name_exists";

/**
 * Saves the stored levers, filters and elasticity again under the next free name. The old scenario
 * is not touched (A-030). Any other error ends the tries at once.
 */
export async function runAgain(
  scenario: Scenario,
  save: (body: ScenarioIn) => Promise<Scenario>,
): Promise<Scenario> {
  const first = firstRun(scenario.name);
  for (let run = first; run < first + MAX_TRIES; run++) {
    const body: ScenarioIn = {
      name: runName(scenario.name, run),
      levers: scenario.levers,
      filters: scenario.filters,
      use_elasticity: scenario.use_elasticity,
    };
    try {
      return await save(body);
    } catch (error) {
      if (!isNameTaken(error)) throw error;
    }
  }
  throw new Error(
    `The names ${runName(scenario.name, first)} to ${runName(scenario.name, first + MAX_TRIES - 1)} are all taken. Save it under another name on the What-If page.`,
  );
}
