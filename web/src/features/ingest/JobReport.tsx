/** What a build has done so far: its stages and the rows that passed. */
import { Check, Circle, Info, LoaderCircle, type LucideIcon, X } from "lucide-react";
import type { IngestJob, IngestStage } from "@/api/types";
import { number, percent } from "@/lib/format";
import { cn } from "@/lib/utils";

const STATES: Record<IngestStage["status"], { word: string; icon: LucideIcon; tone: string }> = {
  pending: { word: "Waiting", icon: Circle, tone: "text-ink-muted" },
  running: { word: "Running", icon: LoaderCircle, tone: "text-accent" },
  done: { word: "Done", icon: Check, tone: "text-positive" },
  failed: { word: "Failed", icon: X, tone: "text-negative" },
};

function Stages({ stages }: { stages: IngestStage[] }) {
  return (
    <ol
      aria-label="Stages"
      className="grid overflow-hidden rounded border border-line sm:auto-cols-fr sm:grid-flow-col"
    >
      {stages.map((stage) => {
        const { word, icon: Icon, tone } = STATES[stage.status];
        const running = stage.status === "running";
        return (
          <li
            key={stage.id}
            className={cn(
              "flex items-center gap-2 border-line px-3 py-2.5 not-first:border-t sm:flex-col sm:items-start sm:gap-1 sm:not-first:border-t-0 sm:not-first:border-l",
              running && "bg-accent-tint",
            )}
          >
            <Icon
              aria-hidden
              className={cn("size-4.5 shrink-0", tone, running && "animate-spin")}
            />
            <span className="font-medium">{stage.label}</span>
            <span className={cn("text-xs max-sm:ml-auto", tone)}>{word}</span>
          </li>
        );
      })}
    </ol>
  );
}

function RowCounts({ job }: { job: IngestJob }) {
  const { rows_in: total, rows_passed: passed, rows_quarantined: out, rows_warned: warned } = job;
  if (total === null || passed === null || out === null) return null;
  const share = (rows: number) => {
    if (total === 0) return null;
    // A few rows of many are not none.
    const few = rows > 0 && rows / total < 0.0005;
    return few ? `< ${percent(0.001)}` : percent(rows / total);
  };
  const figures: { label: string; rows: number; part: string | null }[] = [
    { label: "Rows read", rows: total, part: null },
    { label: "Passed", rows: passed, part: share(passed) },
    { label: "Quarantined", rows: out, part: share(out) },
    ...(warned ? [{ label: "Passed with a warning", rows: warned, part: null }] : []),
  ];
  return (
    <dl className="flex flex-wrap gap-x-10 gap-y-3">
      {figures.map(({ label, rows, part }) => (
        <div key={label}>
          <dt className="text-xs text-ink-muted">{label}</dt>
          <dd className="font-display text-lg font-semibold">
            {number(rows)}
            {part && <span className="ml-1.5 text-sm font-normal text-ink-muted">{part}</span>}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function Rules({ rules }: { rules: IngestJob["quarantined_by_rule"] }) {
  if (rules.length === 0) return null;
  const cell = "border-t border-line py-1.5";
  return (
    <table className="w-full text-sm">
      <caption className="pb-1.5 text-left font-medium">Quarantined rows by rule</caption>
      <thead>
        <tr className="text-xs text-ink-muted">
          <th scope="col" className="pb-1 text-left font-semibold">
            Rule
          </th>
          <th scope="col" className="pb-1 text-right font-semibold">
            Rows
          </th>
        </tr>
      </thead>
      <tbody>
        {rules.map((rule) => (
          <tr key={rule.code}>
            <th scope="row" className={cn(cell, "text-left font-normal")}>
              <span className="mr-1 font-mono text-xs text-ink-muted">{rule.code}</span>{" "}
              {rule.title}
            </th>
            <td className={cn(cell, "pl-3 text-right")}>{number(rule.rows)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function JobReport({ job }: { job: IngestJob }) {
  return (
    <>
      <Stages stages={job.stages} />
      <RowCounts job={job} />
      <Rules rules={job.quarantined_by_rule} />
      {job.notes.length > 0 && (
        <ul aria-label="Notes" className="space-y-1.5 text-ink-muted">
          {job.notes.map((note) => (
            <li key={note} className="flex gap-2">
              <Info aria-hidden className="mt-0.5 size-4 shrink-0" />
              <span className="max-w-prose min-w-0 wrap-anywhere">{note}</span>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
