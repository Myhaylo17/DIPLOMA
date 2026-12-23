/** One TanStack Query hook per endpoint. Every hook passes the abort signal to `fetch`. */
import {
  keepPreviousData,
  QueryCache,
  QueryClient,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { ApiError, apiGet, apiPost, explainPath } from "./client";
import type {
  BenchmarksResponse,
  CompareQuery,
  CompareResponse,
  DecompositionQuery,
  DecompositionResponse,
  ExplainResponse,
  HealthResponse,
  LineageResponse,
  MetaSchema,
  OverviewQuery,
  OverviewResponse,
  PitQuery,
  PitResponse,
  QualitySummary,
  QuarantineQuery,
  QuarantineResponse,
  Scenario,
  ScenarioIn,
  ScenarioList,
  SimulateRequest,
  WhatIfResponse,
} from "./types";

const versionOf = (data: unknown) =>
  (data as { data_version?: string | null } | undefined)?.data_version;

export function createQueryClient(): QueryClient {
  const client: QueryClient = new QueryClient({
    queryCache: new QueryCache({
      // An answer from another version of the data: the database was published again, so what the
      // shell knows about it (profile, periods, run) is out of date as well.
      onSuccess: (data, { queryKey: [endpoint] }) => {
        const version = versionOf(data);
        if (!version || endpoint === "meta" || endpoint === "health") return;
        for (const key of ["meta", "health"]) {
          const known = client.getQueriesData({ queryKey: [key] });
          if (known.some(([, cached]) => cached && versionOf(cached) !== version)) {
            void client.invalidateQueries({ queryKey: [key] });
          }
        }
      },
    }),
    defaultOptions: {
      queries: {
        staleTime: 60_000,
        refetchOnWindowFocus: false,
        // Only "data is being replaced" (503) is worth repeating; a 4xx stays a 4xx.
        retry: (count, error) => error instanceof ApiError && error.status === 503 && count < 2,
      },
    },
  });
  return client;
}

type Profile = string | undefined;

export const useMetaQuery = (profile: Profile, enabled = true) =>
  useQuery({
    enabled,
    queryKey: ["meta", profile],
    queryFn: ({ signal }) => apiGet<MetaSchema>("/meta/schema", { profile }, signal),
    staleTime: 5 * 60_000,
  });

export const useHealthQuery = (profile: Profile) =>
  useQuery({
    queryKey: ["health", profile],
    queryFn: ({ signal }) => apiGet<HealthResponse>("/health", { profile }, signal),
  });

export const useOverviewQuery = (query: OverviewQuery) =>
  useQuery({
    queryKey: ["overview", query],
    queryFn: ({ signal }) => apiGet<OverviewResponse>("/overview", query, signal),
    placeholderData: keepPreviousData,
  });

export const useDecompositionQuery = (query: DecompositionQuery) =>
  useQuery({
    queryKey: ["decomposition", query],
    queryFn: ({ signal }) => apiGet<DecompositionResponse>("/decomposition", query, signal),
    placeholderData: keepPreviousData,
  });

export const useCompareQuery = (query: CompareQuery) =>
  useQuery({
    queryKey: ["compare", query],
    queryFn: ({ signal }) => apiGet<CompareResponse>("/decomposition/compare", query, signal),
    placeholderData: keepPreviousData,
  });

export type Simulation = WhatIfResponse & { request: SimulateRequest };

export const useSimulateQuery = (profile: Profile, request: SimulateRequest) =>
  useQuery({
    queryKey: ["simulate", profile, request],
    // The answer keeps its request: while the next one loads, the old answer is still on screen.
    queryFn: async ({ signal }): Promise<Simulation> => ({
      ...(await apiPost<WhatIfResponse>("/whatif/simulate", request, { profile }, signal)),
      request,
    }),
    placeholderData: keepPreviousData,
  });

export const useScenariosQuery = (profile: Profile) =>
  useQuery({
    queryKey: ["scenarios", profile],
    queryFn: ({ signal }) => apiGet<ScenarioList>("/whatif/scenarios", { profile }, signal),
  });

export function useSaveScenario(profile: Profile) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (scenario: ScenarioIn) =>
      apiPost<Scenario>("/whatif/scenarios", scenario, { profile }),
    onSuccess: () => client.invalidateQueries({ queryKey: ["scenarios", profile] }),
  });
}

export const usePitQuery = (query: PitQuery) =>
  useQuery({
    queryKey: ["pit", query],
    queryFn: ({ signal }) => apiGet<PitResponse>("/audit/pit", query, signal),
    placeholderData: keepPreviousData,
  });

export const useQualityQuery = (profile: Profile, batchId?: string) =>
  useQuery({
    queryKey: ["quality", profile, batchId],
    queryFn: ({ signal }) =>
      apiGet<QualitySummary>("/quality/summary", { profile, batch_id: batchId }, signal),
    placeholderData: keepPreviousData,
  });

export const useQuarantineQuery = (query: QuarantineQuery) =>
  useQuery({
    queryKey: ["quarantine", query],
    queryFn: ({ signal }) => apiGet<QuarantineResponse>("/quality/quarantine", query, signal),
    placeholderData: keepPreviousData,
  });

/** The pipeline graph; with a node also what that node depends on and what depends on it. */
export const useLineageQuery = (profile: Profile, impact?: string) =>
  useQuery({
    queryKey: ["lineage", profile, impact],
    queryFn: ({ signal }) => apiGet<LineageResponse>("/lineage", { profile, impact }, signal),
    placeholderData: keepPreviousData,
  });

export const useBenchmarksQuery = (profile: Profile) =>
  useQuery({
    queryKey: ["benchmarks", profile],
    queryFn: ({ signal }) => apiGet<BenchmarksResponse>("/benchmarks", { profile }, signal),
  });

export const useExplainQuery = (key: string | null) =>
  useQuery({
    queryKey: ["explain", key],
    queryFn: ({ signal }) => apiGet<ExplainResponse>(explainPath(key ?? ""), {}, signal),
    enabled: key !== null,
  });
