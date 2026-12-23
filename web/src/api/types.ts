/** Short names for the generated OpenAPI schemas (ADR-0005). No type is written by hand here. */
import type { components, operations } from "./generated/schema";

type S = components["schemas"];

export type Num = S["Num"];
export type ApiErrorBody = S["ErrorResponse"];
export type MetaSchema = S["MetaSchema"];
export type MetricMeta = S["MetricOut"];
export type LeverMeta = S["LeverOut"];
export type HealthResponse = S["HealthResponse"];
export type Notice = S["NoticeOut"];
export type PeriodOut = S["PeriodOut"];
export type OverviewResponse = S["OverviewResponse"];
export type Kpi = S["KpiOut"];
export type Matrix = S["MatrixOut"];
export type MatrixPoint = S["MatrixPointOut"];
export type Week = S["WeekOut"];
export type DecompositionResponse = S["DecompositionResponse"];
export type Step = S["StepOut"];
export type TreeValue = S["TreeValueOut"];
export type SegmentRow = S["SegmentRow"];
export type CompareResponse = S["CompareResponse"];
export type MethodResult = S["MethodOut"];
export type SimulateRequest = S["SimulateRequest"];
export type WhatIfResponse = S["WhatIfResponse"];
export type Outcome = S["OutcomeOut"];
export type FanPoint = S["FanOut"];
export type TornadoRow = S["TornadoOut"];
export type ScenarioIn = S["ScenarioIn"];
export type Scenario = S["ScenarioOut"];
export type ScenarioList = S["ScenarioList"];
export type PitResponse = S["PitResponse"];
export type PitDiscrepancy = S["PitDiscrepancy"];
export type PitVersion = S["VersionOut"];
export type QualitySummary = S["QualitySummaryResponse"];
export type QuarantineResponse = S["QuarantineResponse"];
export type QuarantineItem = S["QuarantineItem"];
export type BenchmarksResponse = S["BenchmarksResponse"];
export type Experiment = S["ExperimentOut"];
export type ExplainResponse = S["ExplainResponse"];
export type LineageResponse = S["LineageResponse"];

export type DecompositionQuery = NonNullable<operations["decomposition"]["parameters"]["query"]>;
export type OverviewQuery = NonNullable<operations["overview"]["parameters"]["query"]>;
export type CompareQuery = NonNullable<operations["decomposition_compare"]["parameters"]["query"]>;
export type PitQuery = NonNullable<operations["audit_pit"]["parameters"]["query"]>;
export type QuarantineQuery = NonNullable<operations["quality_quarantine"]["parameters"]["query"]>;
