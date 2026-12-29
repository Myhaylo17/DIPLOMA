import type {
  AuthProviders,
  BacktestResponse,
  BenchmarksResponse,
  BlastResponse,
  BridgeResponse,
  CompareResponse,
  ConcentrationResponse,
  DecompositionResponse,
  ExplainResponse,
  GoalSeekRequest,
  GoalSeekResponse,
  HealthResponse,
  IngestLimits,
  LineageResponse,
  MetaSchema,
  OverviewResponse,
  PitResponse,
  QualitySummary,
  QuarantineResponse,
  ReleaseDiffResponse,
  SurfaceResponse,
  WhatIfResponse,
  WorkspaceList,
} from "@/api/types";
import backtest from "./fixtures/backtest.json";
import benchmarks from "./fixtures/benchmarks.json";
import blast from "./fixtures/blast.json";
import blastSelected from "./fixtures/blast_selected.json";
import bridge from "./fixtures/bridge.json";
import compare from "./fixtures/compare.json";
import concentration from "./fixtures/concentration.json";
import decomposition from "./fixtures/decomposition.json";
import decompositionSum from "./fixtures/decomposition_sum.json";
import explain from "./fixtures/explain.json";
import goalSeek from "./fixtures/goal_seek.json";
import health from "./fixtures/health.json";
import lineage from "./fixtures/lineage.json";
import meta from "./fixtures/meta.json";
import overview from "./fixtures/overview.json";
import pit from "./fixtures/pit.json";
import pitCosts from "./fixtures/pit_costs.json";
import pitFleet from "./fixtures/pit_fleet.json";
import quality from "./fixtures/quality.json";
import quarantine from "./fixtures/quarantine.json";
import releaseDiff from "./fixtures/release_diff.json";
import simulate from "./fixtures/simulate.json";
import surface from "./fixtures/surface.json";

/** Recorded responses (see README.md); JSON modules are wider than the generated types. */
export const fixtures = {
  meta: meta as unknown as MetaSchema,
  health: health as unknown as HealthResponse,
  overview: overview as unknown as OverviewResponse,
  decomposition: decomposition as unknown as DecompositionResponse,
  decompositionSum: decompositionSum as unknown as DecompositionResponse,
  bridge: bridge as unknown as BridgeResponse,
  compare: compare as unknown as CompareResponse,
  pit: pit as unknown as PitResponse,
  pitCosts: pitCosts as unknown as PitResponse,
  pitFleet: pitFleet as unknown as PitResponse,
  quality: quality as unknown as QualitySummary,
  quarantine: quarantine as unknown as QuarantineResponse,
  releaseDiff: releaseDiff as unknown as ReleaseDiffResponse,
  benchmarks: benchmarks as unknown as BenchmarksResponse,
  simulate: simulate as unknown as WhatIfResponse,
  lineage: lineage as unknown as LineageResponse,
  blast: blast as unknown as BlastResponse,
  blastSelected: blastSelected as unknown as BlastResponse,
  /** One request and its answer per kind of answer. */
  goalSeek: goalSeek as unknown as Record<
    keyof typeof goalSeek,
    { request: GoalSeekRequest; response: GoalSeekResponse }
  >,
  surface: surface as unknown as SurfaceResponse,
  concentration: concentration as unknown as ConcentrationResponse,
  backtest: backtest as unknown as BacktestResponse,
  explain: explain as unknown as ExplainResponse,
};

/** The built-in data sets of the recorded schema. */
export const workspaces: WorkspaceList = {
  workspaces: fixtures.meta.profiles.map((p, i) => ({
    id: p.id,
    name: p.label,
    kind: i === 0 ? "base" : "builtin",
    readonly: true,
    data_label: p.data_label,
    run_id: null,
    source_file: null,
    rows_passed: null,
    rows_quarantined: null,
    created_at: null,
  })),
};

export const ingestLimits: IngestLimits = {
  max_bytes: 2_147_483_648,
  max_rows: 15_000_000,
  max_columns: 100,
  max_segment_values: 50,
  min_months: 2,
  max_workspaces: 20,
  max_unpacked_bytes: 8_589_934_592,
  timeout_seconds: 600,
  compact_from_rows: 2_000_000,
  extensions: [".csv", ".csv.gz", ".parquet", ".json", ".jsonl", ".ndjson"],
  formats: [
    { extension: ".csv", label: "CSV", compact: false },
    { extension: ".csv.gz", label: "CSV, compressed with gzip", compact: true },
    { extension: ".parquet", label: "Parquet", compact: true },
    { extension: ".json", label: "JSON", compact: false },
    { extension: ".jsonl", label: "JSON lines", compact: false },
    { extension: ".ndjson", label: "JSON lines", compact: false },
  ],
};

/** A server without a provider and without a mail service, as it is started on a laptop. */
export const authProviders: AuthProviders = {
  providers: [{ id: "email_otp", label: "Email", kind: "otp" }],
  email_delivery: "console",
  resend_after_seconds: 60,
  code_length: 6,
  password_min_length: 10,
  password_max_length: 128,
};

export interface Call {
  url: URL;
  init: RequestInit | undefined;
}

type Handler = (call: Call) => unknown;

const DEFAULTS: Record<string, Handler> = {
  "/meta/schema": () => fixtures.meta,
  "/health": () => fixtures.health,
  "/auth/me": () => ({ user: null }),
  "/auth/providers": () => authProviders,
  "/workspaces": () => workspaces,
  "/ingest/limits": () => ingestLimits,
  "/overview": () => fixtures.overview,
  "/decomposition": ({ url }) =>
    url.searchParams.get("metric_id") === fixtures.decompositionSum.metric_id
      ? fixtures.decompositionSum
      : fixtures.decomposition,
  "/decomposition/bridge": () => fixtures.bridge,
  "/decomposition/compare": () => fixtures.compare,
  "/audit/pit": ({ url }) => {
    const id = url.searchParams.get("audit_id");
    return [fixtures.pitCosts, fixtures.pitFleet].find((f) => f.audit === id) ?? fixtures.pit;
  },
  "/audit/release-diff": () => fixtures.releaseDiff,
  "/quality/summary": () => fixtures.quality,
  "/quality/quarantine": () => fixtures.quarantine,
  "/benchmarks": () => fixtures.benchmarks,
  "/lineage": () => fixtures.lineage,
  // The recorded selection answers any selection; a test of another one brings its own handler.
  "/lineage/blast-radius": ({ url }) =>
    url.searchParams.has("rules") ? fixtures.blastSelected : fixtures.blast,
  "/decomposition/concentration": () => fixtures.concentration,
  "/whatif/surface": () => fixtures.surface,
  "/whatif/goal-seek": () => fixtures.goalSeek.solved.response,
  "/whatif/backtest": () => fixtures.backtest,
  "/whatif/simulate": () => fixtures.simulate,
  "/whatif/scenarios": () => ({ scenarios: [] }),
};

/** Replaces `fetch` with the recorded API; returns the calls made. */
export function mockApi(overrides: Record<string, Handler> = {}): Call[] {
  const calls: Call[] = [];
  const handlers = { ...DEFAULTS, ...overrides };
  vi.stubGlobal("fetch", async (input: string, init?: RequestInit) => {
    const call = { url: new URL(input, "http://localhost"), init };
    calls.push(call);
    const route = call.url.pathname.replace("/api/v1", "");
    const handler = route.startsWith("/lineage/explain/")
      ? (handlers["/lineage/explain"] ?? (() => fixtures.explain))
      : handlers[route];
    if (!handler) return new Response("{}", { status: 404 });
    const body = await handler(call);
    return body instanceof Response ? body : new Response(JSON.stringify(body), { status: 200 });
  });
  return calls;
}
