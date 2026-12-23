import { Info } from "lucide-react";
import type { QualitySummary } from "@/api/types";
import { Badge, type Tone } from "@/components/Badge";
import { Hint } from "@/components/Hint";

export type Rule = QualitySummary["rules"][number];

export const SEVERITY: Record<string, Tone> = {
  error: "quarantine",
  warning: "warning",
  alert: "neutral",
};

/** What a rule looks for, what it protects and what happens to the row; the texts are the API's. */
export function RuleCard({ rule }: { rule: Rule }) {
  const lines = [
    ["Checks", rule.checks],
    ["Risk", rule.risk],
    ["Action", rule.action],
  ] as const;
  return (
    <div>
      <div className="flex items-start justify-between gap-4 border-b border-line px-3.5 py-2.5">
        <p className="text-sm font-semibold">
          <span className="text-ink-muted">{rule.code}</span> {rule.title}
        </p>
        <Badge tone={SEVERITY[rule.severity] ?? "neutral"}>{rule.severity}</Badge>
      </div>
      <dl className="space-y-2 px-3.5 py-3">
        {lines.map(([label, text]) => (
          <div key={label} className="grid grid-cols-[3.25rem_minmax(0,1fr)] gap-x-3">
            <dt className="font-medium text-ink-muted">{label}</dt>
            <dd className="leading-relaxed">{text}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

/** Code and name of a rule; pointing at it or focusing it explains it. */
export function RuleName({ rule }: { rule: Rule }) {
  return (
    <Hint
      info
      side="right"
      className="w-88 max-w-[calc(100vw-2rem)] p-0"
      content={<RuleCard rule={rule} />}
    >
      <button
        type="button"
        className="group/rule inline-flex cursor-help items-center gap-1.5 rounded-xs whitespace-nowrap"
      >
        <span className="font-medium">{rule.code}</span>{" "}
        <span className="font-mono text-xs">{rule.name}</span>
        <Info
          aria-hidden
          className="size-3.5 text-ink-muted group-hover/rule:text-accent group-focus-visible/rule:text-accent"
        />
      </button>
    </Hint>
  );
}
