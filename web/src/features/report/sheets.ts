/** The sheets of the executive report, from the answers of the API. No React here. */
import { OUTCOMES } from "@/api/contract";
import type { MetaSchema, Notice, Num, Scenario } from "@/api/types";
import type { Cell, CellFormat, Formatted, Sheet } from "@/lib/excel";
import { changeByUnit, period, relativeChange, timestamp } from "@/lib/format";
import { driverRows } from "@/features/decomposition/DriversPanel";
import { describeLevers } from "@/features/whatif/LeverPanel";
import { UNMEASURED_COVERAGE, unmeasuredStatement } from "@/features/whatif/unmeasured";
import { spreadOf } from "@/features/scenarios/compare";
import { dimensionLabel, metricLabel, segmentLabel, valueWithId } from "@/state/appContext";
import type { Filters } from "@/state/urlState";
import { filterText } from "@/shell/useReport";
import type { Answers } from "./answers";

export const SHEET = {
  summary: "Summary & Provenance",
  kpis: "KPIs",
  drivers: "Change Drivers",
  decomposition: "Decomposition",
  scenarios: "Scenarios",
} as const;

export interface ReportInput {
  meta: MetaSchema;
  answers: Answers;
  version: string;
  /** Filters of the link; the answers were asked for them. */
  filters: Filters | null;
  exportedAt: Date;
}

type NumFormat = Exclude<CellFormat, "text">;

const FORMATS: Partial<Record<string, NumFormat>> = {
  money: "money",
  share: "share",
  days: "days",
  count: "count",
  microseconds: "microseconds",
  elasticity: "elasticity",
};

/** The Excel format of a unit of the API. */
export const formatOf = (unit: string): NumFormat => FORMATS[unit] ?? "number";

const cell = (num: Num | null | undefined, format: NumFormat): Formatted => ({
  value: num?.value ?? null,
  format,
});

const VERB = { up: "rose by", down: "fell by", flat: "did not change" } as const;

/** The first line of the report, in the numbers of the API. */
export function headlineSentence({ overview, decomposition }: Answers): string {
  const { headline, base, comparison } = overview;
  const unit = overview.kpis.find((k) => k.id === headline.metric_id)?.unit ?? decomposition.unit;
  const when = `in ${period(comparison.start, comparison.end)} against ${period(base.start, base.end)}`;
  if (headline.direction === "flat") return `${overview.metric_label} did not change ${when}.`;
  const baseValue = overview.kpis.find((k) => k.id === headline.metric_id)?.base?.value ?? null;
  const size = changeByUnit(Math.abs(headline.change.value), unit, { signed: false });
  const share = headline.change_pct
    ? ` (${relativeChange(headline.change_pct.value, baseValue)})`
    : "";
  return `${overview.metric_label} ${VERB[headline.direction]} ${size}${share} ${when}.`;
}

/** As on the cards: none for a share, a ratio for a tiny base, `n/m` for a base of 0 or below. */
function relativeCell(kpi: Answers["overview"]["kpis"][number]): Cell {
  if (kpi.unit === "share" || !kpi.change_pct) return null;
  const { value } = kpi.change_pct;
  const text = relativeChange(value, kpi.base?.value ?? null);
  return text.endsWith("%") ? value : text;
}

function scenarioNotices(meta: MetaSchema, figured: Scenario[]): string[] {
  return figured.flatMap((s) => [
    ...(s.use_elasticity || s.result?.notices.some((n) => n.code === "elasticity_off")
      ? []
      : [
          `Elasticity is off in "${s.name}": customers are assumed not to react to a price change.`,
        ]),
    ...(s.result?.notices ?? []).map((n: Notice) => `${s.name}: ${n.message}`),
    ...[s.result && unmeasuredStatement(meta, s.result, s.levers)].flatMap((text) =>
      text ? [`${s.name}: ${text} ${UNMEASURED_COVERAGE}`] : [],
    ),
  ]);
}

interface ScenarioSplit {
  /** Rows with figures: one per scenario and outcome. */
  figured: { scenario: Scenario; outcome: (typeof OUTCOMES)[number] }[];
  /** Scenarios that enter with figures. */
  current: Scenario[];
  /** Scenarios named without figures, and why. */
  other: { scenario: Scenario; reason: string }[];
}

/** A scenario enters with figures only if it is not stale and was saved on this report's data. */
export function splitScenarios(scenarios: Scenario[], version: string): ScenarioSplit {
  const split: ScenarioSplit = { figured: [], current: [], other: [] };
  for (const scenario of scenarios) {
    if (scenario.stale || scenario.data_version !== version) {
      const reason = scenario.stale
        ? "Saved on older data"
        : "Its data version cannot be matched to this report";
      split.other.push({ scenario, reason });
      continue;
    }
    const outcomes = OUTCOMES.filter((outcome) => spreadOf(scenario, outcome));
    if (outcomes.length === 0) {
      split.other.push({ scenario, reason: "No stored result" });
      continue;
    }
    split.current.push(scenario);
    split.figured.push(...outcomes.map((outcome) => ({ scenario, outcome })));
  }
  return split;
}

export function buildSheets(input: ReportInput): Sheet[] {
  const { meta, answers, version, filters, exportedAt } = input;
  const { overview, decomposition, health, scenarios } = answers;
  const unit = decomposition.unit;
  const amount = formatOf(unit);
  const periods = `P0 ${period(overview.base.start, overview.base.end)} → P1 ${period(overview.comparison.start, overview.comparison.end)}`;
  const run = health.data["run_id"];
  const origin: Sheet["facts"] = [
    ["Period", periods],
    ["Data version", version],
  ];
  const withFigures = scenarios ? splitScenarios(scenarios.scenarios, version) : null;

  const sheets: Sheet[] = [
    summary(),
    {
      title: "Key indicators",
      sheetName: SHEET.kpis,
      facts: [...origin, ["Filters", filterText(meta, filters)]],
      columns: [
        { header: "Indicator", format: "text" },
        { header: "Unit", format: "text" },
        { header: "Base (P0)", format: "number" },
        { header: "Comparison (P1)", format: "number" },
        { header: "Change", format: "number" },
        { header: "Change, %", format: "share" },
      ],
      rows: overview.kpis.map((k): Cell[] => {
        const format = formatOf(k.unit);
        return [
          k.label,
          k.unit === "share" ? "share (change in percentage points)" : k.unit,
          cell(k.base, format),
          cell(k.comparison, format),
          cell(k.change, format),
          relativeCell(k),
        ];
      }),
    },
    drivers(),
    decompositionSheet(),
  ];
  if (scenarios && withFigures) sheets.push(scenariosSheet(scenarios.scenarios, withFigures));
  return sheets;

  function summary(): Sheet {
    const drop = overview.headline.top_drop;
    const caveats = [
      ...new Set([
        ...overview.notices.map((n) => n.message),
        ...decomposition.notices.map((n) => n.message),
        ...scenarioNotices(meta, withFigures?.current ?? []),
      ]),
    ];
    const rows: Cell[][] = [
      ["Headline", headlineSentence(answers)],
      ...(drop
        ? [
            [
              "Largest drop",
              `${segmentLabel(meta, drop.segment)}: ${changeByUnit(drop.change.value, unit)}, mostly ${drop.factor_label} ${changeByUnit(drop.factor_effect.value, unit)}.`,
            ],
          ]
        : []),
      ...caveats.map((message) => ["Caveat", message]),
      ...(scenarios && withFigures
        ? [
            [
              "Scenarios",
              scenarios.scenarios.length === 0
                ? "None saved for this profile."
                : `${withFigures.current.length} with figures; ${withFigures.other.length} without figures, named on the sheet ${SHEET.scenarios}.`,
            ],
          ]
        : [
            [
              "Left out",
              `Sheet ${SHEET.scenarios}: ${meta.capabilities.whatif_note ?? "this profile has no What-If."}`,
            ],
          ]),
    ];
    return {
      title: "Executive Report",
      sheetName: SHEET.summary,
      facts: [
        ["Profile", meta.profile.label],
        ["Data", meta.profile.data_label],
        ["Metric", metricLabel(meta, overview.metric_id)],
        ...origin,
        ["Filters", filterText(meta, filters)],
        ...(run ? ([["Run", run]] as Sheet["facts"]) : []),
        ["Exported", timestamp(exportedAt.toISOString())],
      ],
      columns: [
        { header: "Topic", format: "text" },
        { header: "Statement", format: "text" },
      ],
      rows,
    };
  }

  function drivers(): Sheet {
    return {
      title: "Change drivers",
      sheetName: SHEET.drivers,
      facts: [
        ...origin,
        ["Metric", decomposition.metric_label],
        ["Reading", "An accounting split, not a proof of cause."],
        ...(decomposition.drivers.length === 0
          ? ([["Note", "No factor moved between the periods."]] as Sheet["facts"])
          : []),
      ],
      columns: [
        { header: "Factor", format: "text" },
        { header: "Factor total", format: amount },
        { header: "Broken down by", format: "text" },
        { header: "Value", format: "text" },
        { header: "Effect", format: amount },
        { header: "Share of the gross movement", format: "share" },
      ],
      rows: driverRows(decomposition.drivers).map((r): Cell[] => [
        r.driver.label,
        r.driver.effect.value,
        r.group ? dimensionLabel(meta, r.group.dimension) : "All",
        r.group
          ? r.value === null
            ? "Others"
            : valueWithId(meta, r.group.dimension, r.value)
          : "All",
        r.effect.value,
        r.share?.value,
      ]),
    };
  }

  function decompositionSheet(): Sheet {
    const factors = decomposition.steps.filter((s) => s.kind === "factor");
    const mode = meta.zero_modes.find((m) => m.id === decomposition.zero_mode)?.label;
    return {
      title: "Decomposition",
      sheetName: SHEET.decomposition,
      facts: [
        ...origin,
        ["Metric", decomposition.metric_label],
        ...(mode ? ([["Zero segments", mode]] as Sheet["facts"]) : []),
      ],
      columns: [
        { header: "Step", format: "text" },
        { header: "Kind", format: "text" },
        { header: "Effect", format: amount },
        { header: "Share of change", format: "share" },
      ],
      rows: [
        ...decomposition.steps.map((s): Cell[] => [
          s.label,
          s.kind === "factor" ? "Factor" : "Entry/exit",
          s.value.value,
          s.share_of_change?.value,
        ]),
        ["Residual", "Check", decomposition.residual.value, null],
        [
          "Relative residual",
          "Check",
          { value: decomposition.relative_residual.value, format: "scientific" },
          null,
        ],
        [`Change of ${decomposition.metric_label}`, "Total", decomposition.change.value, null],
      ],
      more: [
        {
          heading: "By segment",
          columns: [
            ...meta.segment_by.map((dim) => ({
              header: dimensionLabel(meta, dim),
              format: "text" as const,
            })),
            { header: "Base (P0)", format: amount },
            { header: "Comparison (P1)", format: amount },
            { header: "Change", format: amount },
            ...factors.map((f) => ({ header: f.label, format: amount })),
            { header: "Entry/exit", format: amount },
          ],
          rows: decomposition.segments.map((seg): Cell[] => [
            ...meta.segment_by.map((dim) => valueWithId(meta, dim, seg.key[dim] ?? "")),
            seg.base.value,
            seg.comparison.value,
            seg.change.value,
            ...factors.map((f) => seg.effects[f.id]?.value),
            seg.entry_exit.value,
          ]),
        },
      ],
    };
  }

  function scenariosSheet(all: Scenario[], split: ScenarioSplit): Sheet {
    const details = (s: Scenario): [string, string, string] => [
      describeLevers(meta, s.levers, valueWithId),
      filterText(meta, s.filters),
      s.use_elasticity ? "On" : "Off",
    ];
    const main: Sheet = {
      title: "Saved scenarios",
      sheetName: SHEET.scenarios,
      facts: [
        ...origin,
        [
          "Reading",
          "Each result was stored when the scenario was saved. The intervals cover the uncertainty of the model, not every way the market can surprise.",
        ],
      ],
      columns: [
        { header: "Scenario", format: "text" },
        { header: "Outcome", format: "text" },
        { header: "Levers", format: "text" },
        { header: "Filters", format: "text" },
        { header: "Elasticity", format: "text" },
        { header: "Baseline", format: "money" },
        { header: "Median change", format: "money" },
        { header: "P5 change", format: "money" },
        { header: "P95 change", format: "money" },
        { header: "Probability of a gain", format: "share" },
        { header: "Extrapolated", format: "text" },
        { header: "Data version", format: "text" },
        { header: "Saved", format: "text" },
      ],
      rows: split.figured.flatMap(({ scenario: s, outcome }): Cell[][] => {
        const spread = spreadOf(s, outcome);
        if (!spread) return [];
        return [
          [
            s.name,
            metricLabel(meta, outcome),
            ...details(s),
            spread.baseline.value,
            spread.median.value,
            spread.low.value,
            spread.high.value,
            spread.probability?.value ?? null,
            s.result?.extrapolation_risk ? "Yes" : "No",
            s.data_version,
            timestamp(s.created_at),
          ],
        ];
      }),
    };
    if (all.length === 0) {
      return {
        ...main,
        columns: [{ header: "Message", format: "text" }],
        rows: [["No scenarios are saved for this profile."]],
      };
    }
    if (split.other.length === 0) return main;
    return {
      ...main,
      more: [
        {
          heading: "Named without figures",
          columns: [
            { header: "Scenario", format: "text" },
            { header: "Why", format: "text" },
            { header: "Levers", format: "text" },
            { header: "Filters", format: "text" },
            { header: "Elasticity", format: "text" },
            { header: "Data version", format: "text" },
            { header: "Saved", format: "text" },
          ],
          rows: split.other.map(({ scenario: s, reason }): Cell[] => [
            s.name,
            reason,
            ...details(s),
            s.data_version,
            timestamp(s.created_at),
          ]),
        },
      ],
    };
  }
}
