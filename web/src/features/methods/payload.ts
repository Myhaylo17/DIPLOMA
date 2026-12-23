/**
 * Typed views of stored experiment files. `/benchmarks` passes a file through as it is, so its
 * shape is checked here; a file of an unknown shape gives `null` and the page shows headlines only.
 */
import type { Experiment } from "@/api/types";

type Json = Record<string, unknown>;

const isObject = (v: unknown): v is Json =>
  typeof v === "object" && v !== null && !Array.isArray(v);
const num = (v: unknown): number | null => (typeof v === "number" ? v : null);
const str = (v: unknown): string | null => (typeof v === "string" ? v : null);

export type Run = Experiment["runs"][number];

export interface PlantedEvent {
  event: string;
  metric: string;
  factor: string;
  base: string;
  comparison: string;
  planted: number;
  found: number;
  /** |found − planted| / |ΔV|, the metric of E1 (KB §4.4). */
  error: number;
  errorVsEffect: number;
  withinTarget: boolean;
}

export interface EventsRun {
  target: number;
  events: PlantedEvent[];
}

export function readEvents(payload: unknown): EventsRun | null {
  if (!isObject(payload) || !Array.isArray(payload["events"])) return null;
  const target = num(payload["target_error"]);
  if (target === null) return null;
  const events = payload["events"].flatMap((e: unknown): PlantedEvent[] => {
    if (!isObject(e)) return [];
    const [event, metric, factor] = [str(e["event"]), str(e["metric"]), str(e["factor"])];
    const [base, comparison] = [str(e["base"]), str(e["comparison"])];
    const [planted, found] = [num(e["effect_planted"]), num(e["effect_found"])];
    const [error, errorVsEffect] = [num(e["error"]), num(e["error_vs_effect"])];
    if (!event || !metric || !factor || !base || !comparison) return [];
    if (planted === null || found === null || error === null || errorVsEffect === null) return [];
    const withinTarget = e["within_target"] === true;
    return [
      {
        event,
        metric,
        factor,
        base,
        comparison,
        planted,
        found,
        error,
        errorVsEffect,
        withinTarget,
      },
    ];
  });
  return events.length > 0 ? { target, events } : null;
}

export interface MethodStats {
  method: string;
  maxResidual: number;
  maxSpread: number;
  /** Share of the scenarios with a relative residual within the tolerance. */
  exactShare: number;
  medianUs: number;
}

export interface MethodsRun {
  scenarios: number;
  tolerance: number;
  methods: MethodStats[];
}

export function readMethods(payload: unknown): MethodsRun | null {
  if (!isObject(payload) || !isObject(payload["methods"])) return null;
  const [scenarios, tolerance] = [num(payload["scenarios"]), num(payload["rtol"])];
  if (scenarios === null || tolerance === null) return null;
  const stat = (m: Json, field: string, name: string) => {
    const block = m[field];
    return isObject(block) ? num(block[name]) : null;
  };
  const methods = Object.entries(payload["methods"]).flatMap(([method, m]): MethodStats[] => {
    if (!isObject(m)) return [];
    const maxResidual = stat(m, "relative_residual", "max");
    const maxSpread = stat(m, "order_spread_24", "max");
    const exactShare = num(m["share_within_rtol"]);
    const medianUs = stat(m, "microseconds_per_call", "median");
    if (maxResidual === null || maxSpread === null || exactShare === null || medianUs === null) {
      return [];
    }
    return [{ method, maxResidual, maxSpread, exactShare, medianUs }];
  });
  return methods.length > 0 ? { scenarios, tolerance, methods } : null;
}

/** The explainable number of a stored run at a path of its payload, if the API made it a headline. */
export function headline(run: Run, path: string) {
  return run.headlines.find((h) => h.path === path)?.value ?? null;
}

/** The run made on the data on screen when there is one, otherwise the first. */
export function defaultRun(runs: Run[], runId: string | undefined): Run | undefined {
  return runs.find((r) => r.run_id !== null && r.run_id === runId) ?? runs[0];
}
