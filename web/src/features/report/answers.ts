/** The answers a report is made of: the page's own cached ones where they exist, else asked. */
import type { QueryClient } from "@tanstack/react-query";
import { apiGet } from "@/api/client";
import type {
  DecompositionQuery,
  DecompositionResponse,
  HealthResponse,
  OverviewQuery,
  OverviewResponse,
  ScenarioList,
} from "@/api/types";

export interface Answers {
  overview: OverviewResponse;
  decomposition: DecompositionResponse;
  health: HealthResponse;
  /** `null`: the profile has no What-If, so there is nothing to ask. */
  scenarios: ScenarioList | null;
}

export interface Scope {
  profile: string | undefined;
  overview: OverviewQuery;
  decomposition: DecompositionQuery;
  whatif: boolean;
}

/** A failed answer or answers that disagree: the message says which. */
export class ReportError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "ReportError";
  }
}

const failure = (reason: unknown) => (reason instanceof Error ? reason.message : "unknown error");

/**
 * The query keys are those of the hooks the pages use, so what a page has already loaded is reused.
 * `fresh` asks again: a retry after disagreeing versions must not be served the same old answer.
 */
export async function fetchAnswers(
  client: QueryClient,
  scope: Scope,
  fresh: boolean,
): Promise<Answers> {
  const staleTime = fresh ? 0 : undefined;
  const ask = <T>(queryKey: unknown[], path: string, query: object) =>
    client.query({
      queryKey,
      queryFn: ({ signal }) => apiGet<T>(path, query as Record<string, string>, signal),
      ...(staleTime === undefined ? {} : { staleTime }),
    });
  const { profile } = scope;
  const asked = await Promise.allSettled([
    ask<OverviewResponse>(["overview", scope.overview], "/overview", scope.overview),
    ask<DecompositionResponse>(
      ["decomposition", scope.decomposition],
      "/decomposition",
      scope.decomposition,
    ),
    ask<HealthResponse>(["health", profile], "/health", { profile }),
    scope.whatif
      ? ask<ScenarioList>(["scenarios", profile], "/whatif/scenarios", { profile })
      : Promise.resolve(null),
  ]);
  const names = ["Overview", "Decomposition", "Health", "Scenarios"];
  const failed = asked.flatMap((r, i) =>
    r.status === "rejected" ? [`${names[i]} (${failure(r.reason)})`] : [],
  );
  if (failed.length > 0) throw new ReportError(`Could not get ${failed.join("; ")}.`);
  const [overview, decomposition, health, scenarios] = asked.map((r) =>
    r.status === "fulfilled" ? r.value : null,
  ) as [OverviewResponse, DecompositionResponse, HealthResponse, ScenarioList | null];
  return { overview, decomposition, health, scenarios };
}

/** One data version for all answers; otherwise nothing is built. */
export function checkVersions({ overview, decomposition, health }: Answers): string {
  const named = [
    ["Overview", overview.data_version],
    ["Decomposition", decomposition.data_version],
    ["Health", health.data_version],
  ] as const;
  const versions = new Set(named.map(([, v]) => v));
  const [version] = versions;
  if (versions.size === 1 && version) return version;
  const list = named.map(([name, v]) => `${name} ${v ?? "none"}`).join(", ");
  throw new ReportError(
    `The answers come from different data versions (${list}), so no report was built. Data may have been published just now: try again.`,
  );
}
