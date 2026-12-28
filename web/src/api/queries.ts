/** One TanStack Query hook per endpoint. Every hook passes the abort signal to `fetch`. */
import {
  keepPreviousData,
  type Query,
  QueryCache,
  QueryClient,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import {
  ApiError,
  apiDelete,
  apiGet,
  apiPatch,
  apiPost,
  apiUpload,
  explainPath,
  hasCode,
  isUnknownScenario,
} from "./client";
import type {
  BacktestQuery,
  BacktestResponse,
  BenchmarksResponse,
  BlastQuery,
  BlastResponse,
  BridgeQuery,
  BridgeResponse,
  CompareQuery,
  CompareResponse,
  ConcentrationQuery,
  ConcentrationResponse,
  DecompositionQuery,
  DecompositionResponse,
  ExplainResponse,
  GoalSeekRequest,
  GoalSeekResponse,
  HealthResponse,
  IngestJob,
  IngestLimits,
  IngestRunRequest,
  IngestRunResponse,
  IngestUpload,
  LineageResponse,
  MetaSchema,
  OverviewQuery,
  OverviewResponse,
  PitQuery,
  PitResponse,
  QualitySummary,
  QuarantineQuery,
  QuarantineResponse,
  ReleaseDiffQuery,
  ReleaseDiffResponse,
  Scenario,
  ScenarioIn,
  ScenarioList,
  ScenarioRename,
  SimulateRequest,
  SurfaceRequest,
  SurfaceResponse,
  WhatIfResponse,
  WorkspaceList,
} from "./types";

const versionOf = (data: unknown) =>
  (data as { data_version?: string | null } | undefined)?.data_version;

/** Profile a cached answer belongs to; `undefined` is the default profile. */
function profileOf({ queryKey: [endpoint, scope] }: Query): string | undefined {
  // An explain key names its profile itself: `kind:...:p=<profile>:...:n=<node>`.
  if (endpoint === "explain") return /:p=([^:]+)/u.exec(String(scope))?.[1];
  if (typeof scope === "object" && scope !== null) return (scope as { profile?: string }).profile;
  return typeof scope === "string" ? scope : undefined;
}

/** A publication settles in one or two rounds; more in a short time means that answers disagree. */
const MAX_ROUNDS = 3;
const ROUNDS_WINDOW_MS = 10_000;

/**
 * One tab, one version of the data (M11). An answer of another version means that a database was
 * published: everything else that is known of this profile is dropped, or asked again if it is on
 * screen. The saved scenarios carry no version of their own but are judged by it.
 *
 * `rounds` keeps the times of the last refreshes per profile. Without the limit two endpoints that
 * keep naming different versions would make the tab ask for ever.
 */
function followVersion(
  client: QueryClient,
  rounds: Map<string | undefined, number[]>,
  answer: unknown,
  query: Query,
): void {
  const version = versionOf(answer);
  if (!version) return;
  const home = client.getQueryData<MetaSchema>(["meta", undefined])?.profile.id;
  const own = profileOf(query) ?? home;
  const others = client
    .getQueryCache()
    .getAll()
    .filter((q) => q !== query && (profileOf(q) ?? home) === own);
  const old = (q: Query) => {
    // One that is being asked again already must not be aborted by the next new answer.
    if (q.state.isInvalidated) return false;
    const known = versionOf(q.state.data);
    return Boolean(known) && known !== version;
  };
  if (!others.some(old)) return;
  const now = Date.now();
  const recent = (rounds.get(own) ?? []).filter((t) => now - t < ROUNDS_WINDOW_MS);
  if (recent.length >= MAX_ROUNDS) return;
  rounds.set(own, [...recent, now]);
  // Fixed before anything is marked: the client applies a predicate again after marking.
  const list = new Set(
    others.filter((q) => old(q) || (q.queryKey[0] === "scenarios" && q.state.data !== undefined)),
  );
  const outdated = (q: Query) => list.has(q);
  client.removeQueries({ type: "inactive", predicate: outdated });
  void client.invalidateQueries({ predicate: outdated });
}

export function createQueryClient(): QueryClient {
  const rounds = new Map<string | undefined, number[]>();
  const client: QueryClient = new QueryClient({
    queryCache: new QueryCache({
      onSuccess: (data, query) => {
        followVersion(client, rounds, data, query as Query);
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
    // Back from the terminal after an ETL run: the cheapest question that notices new data.
    refetchOnWindowFocus: "always",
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

export const useBridgeQuery = (query: BridgeQuery) =>
  useQuery({
    queryKey: ["bridge", query],
    queryFn: ({ signal }) => apiGet<BridgeResponse>("/decomposition/bridge", query, signal),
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

const scenarioPath = (id: string) => `/whatif/scenarios/${encodeURIComponent(id)}`;

/**
 * Changes the cached list at once and asks for it again. A list that was asked for before the change
 * is dropped first: its answer would bring the old state back.
 */
async function changeScenarios(
  client: QueryClient,
  profile: Profile,
  change: (all: Scenario[]) => Scenario[],
): Promise<void> {
  const queryKey = ["scenarios", profile];
  await client.cancelQueries({ queryKey });
  client.setQueryData<ScenarioList>(queryKey, (old) =>
    old ? { ...old, scenarios: change(old.scenarios) } : old,
  );
  void client.invalidateQueries({ queryKey });
}

export function useRenameScenario(profile: Profile) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, name }: ScenarioRename & { id: string }) =>
      apiPatch<Scenario>(scenarioPath(id), { name } satisfies ScenarioRename, { profile }),
    onSuccess: (saved) =>
      changeScenarios(client, profile, (all) => all.map((s) => (s.id === saved.id ? saved : s))),
    // Deleted elsewhere: the list on screen is out of date.
    onError: (error, { id }) =>
      isUnknownScenario(error)
        ? changeScenarios(client, profile, (all) => all.filter((s) => s.id !== id))
        : undefined,
  });
}

export function useDeleteScenario(profile: Profile) {
  const client = useQueryClient();
  const drop = (id: string) =>
    changeScenarios(client, profile, (all) => all.filter((s) => s.id !== id));
  return useMutation({
    mutationFn: (id: string) => apiDelete(scenarioPath(id), { profile }),
    onSuccess: (_nothing, id) => drop(id),
    onError: (error, id) => (isUnknownScenario(error) ? drop(id) : undefined),
  });
}

export const usePitQuery = (query: PitQuery) =>
  useQuery({
    queryKey: ["pit", query],
    queryFn: ({ signal }) => apiGet<PitResponse>("/audit/pit", query, signal),
    placeholderData: keepPreviousData,
  });

export const useReleaseDiffQuery = (query: ReleaseDiffQuery) =>
  useQuery({
    queryKey: ["release-diff", query],
    queryFn: ({ signal }) => apiGet<ReleaseDiffResponse>("/audit/release-diff", query, signal),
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

/** Catalogue of the error rules and, with `rules`, what would pass if they were off (ADR-0022). */
export const useBlastQuery = (query: BlastQuery, enabled = true) =>
  useQuery({
    enabled,
    queryKey: ["blast", query],
    queryFn: ({ signal }) => apiGet<BlastResponse>("/lineage/blast-radius", query, signal),
    placeholderData: keepPreviousData,
  });

/** Point estimates over two levers; `null` while the page has no pair of axes. */
export const useSurfaceQuery = (profile: Profile, request: SurfaceRequest | null) =>
  useQuery({
    enabled: request !== null,
    queryKey: ["surface", profile, request],
    queryFn: ({ signal }) =>
      apiPost<SurfaceResponse>("/whatif/surface", request, { profile }, signal),
    placeholderData: keepPreviousData,
  });

/**
 * The lever value that gives a wanted change; `null` until the reader asks. The same request always
 * has the same answer, so it is a query: cancelled when another one replaces it, and asked again
 * when other data are published.
 */
export const useGoalSeekQuery = (profile: Profile, request: GoalSeekRequest | null) =>
  useQuery({
    enabled: request !== null,
    queryKey: ["goal-seek", profile, request],
    queryFn: ({ signal }) =>
      apiPost<GoalSeekResponse>("/whatif/goal-seek", request, { profile }, signal),
  });

export const useConcentrationQuery = (query: ConcentrationQuery) =>
  useQuery({
    queryKey: ["concentration", query],
    queryFn: ({ signal }) =>
      apiGet<ConcentrationResponse>("/decomposition/concentration", query, signal),
    placeholderData: keepPreviousData,
  });

export const useBacktestQuery = (query: BacktestQuery, enabled = true) =>
  useQuery({
    queryKey: ["backtest", query],
    enabled,
    queryFn: ({ signal }) => apiGet<BacktestResponse>("/whatif/backtest", query, signal),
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

/** A build that was left alone shows up in the list; after this time nobody waits for it. */
const WATCH_MS = 30 * 60_000;
const WORKSPACES = ["workspaces"];

export interface PendingWorkspace {
  workspaceId: string;
  /** When the window with the progress was closed, in ms. */
  since: number;
}

/** The data sets there are. With `pending` it asks again until that workspace is in the list. */
export const useWorkspacesQuery = (pending: PendingWorkspace | null) =>
  useQuery({
    queryKey: WORKSPACES,
    queryFn: ({ signal }) => apiGet<WorkspaceList>("/workspaces", {}, signal),
    refetchInterval: ({ state: { data } }) =>
      pending !== null &&
      !data?.workspaces.some((w) => w.id === pending.workspaceId) &&
      Date.now() - pending.since < WATCH_MS
        ? 4000
        : false,
  });

/** What the server accepts: its configuration, so it does not change while the tab is open. */
export const useIngestLimitsQuery = () =>
  useQuery({
    queryKey: ["ingest-limits"],
    queryFn: ({ signal }) => apiGet<IngestLimits>("/ingest/limits", {}, signal),
    staleTime: Infinity,
  });

export const useUploadFile = () =>
  useMutation({
    mutationFn: ({ file, signal }: { file: File; signal: AbortSignal }) =>
      apiUpload<IngestUpload>("/ingest/upload", file, signal),
  });

export const useRunIngest = () =>
  useMutation({
    mutationFn: (body: IngestRunRequest) => apiPost<IngestRunResponse>("/ingest/run", body),
  });

export const ingestJobKey = (id: string) => ["ingest-job", id];
export const isFinished = (job: IngestJob | undefined): boolean =>
  job?.status === "succeeded" || job?.status === "failed";

/** The state of a build, asked for every second until it has ended or nobody looks at it. */
export function useIngestJobQuery(id: string) {
  const client = useQueryClient();
  return useQuery({
    queryKey: ingestJobKey(id),
    queryFn: async ({ signal }) => {
      const job = await apiGet<IngestJob>(`/ingest/jobs/${encodeURIComponent(id)}`, {}, signal);
      if (job.status === "succeeded") void client.invalidateQueries({ queryKey: WORKSPACES });
      return job;
    },
    staleTime: 0,
    refetchInterval: ({ state: { data, error } }) => {
      if (isFinished(data) || hasCode(error, "unknown_job")) return false;
      return error ? 3000 : 1000;
    },
  });
}

export function useDeleteWorkspace() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (id: string) => {
      try {
        await apiDelete(`/workspaces/${encodeURIComponent(id)}`);
      } catch (error) {
        // Deleted elsewhere: what was asked for is already so.
        if (!hasCode(error, "unknown_workspace")) throw error;
      }
    },
    onSuccess: async (_nothing, id) => {
      await client.cancelQueries({ queryKey: WORKSPACES });
      client.setQueryData<WorkspaceList>(WORKSPACES, (old) =>
        old ? { ...old, workspaces: old.workspaces.filter((w) => w.id !== id) } : old,
      );
      void client.invalidateQueries({ queryKey: WORKSPACES });
    },
  });
}

/** Forgets every answer about a profile that no longer exists. */
export function dropProfile(client: QueryClient, profile: string): void {
  client.removeQueries({ predicate: (query) => profileOf(query) === profile });
}
