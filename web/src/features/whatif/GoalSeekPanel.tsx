import { Target } from "lucide-react";
import { type SubmitEvent, useId, useMemo, useRef, useState } from "react";
import { OUTCOMES, type OutcomeId } from "@/api/contract";
import { type Simulation, useGoalSeekQuery } from "@/api/queries";
import type { GoalSeekRequest } from "@/api/types";
import { Panel } from "@/components/Panel";
import { ErrorState, LoadingState } from "@/components/QueryState";
import { Segmented } from "@/components/Segmented";
import { Select } from "@/components/Select";
import { Button } from "@/components/ui/button";
import { metricLabel, useApp } from "@/state/appContext";
import type { Levers } from "@/state/urlState";
import { GoalSeekAnswer } from "./GoalSeekAnswer";
import {
  defaultLever,
  goalRequest,
  isApplied,
  parseAmount,
  sameRequest,
  type TargetUnit,
} from "./goalSeek";
import { outcomesOf } from "./ResultCards";
import { axisOptions, encodeAxis } from "./surface";

interface GoalSeekPanelProps {
  data: Simulation;
  /** The levers as the sliders show them now. */
  draft: Levers;
  onApply: (levers: Levers) => void;
}

/** Which value of one lever gives a wanted change (ADR-0024). Asks only when the button is used. */
export function GoalSeekPanel({ data, draft, onApply }: GoalSeekPanelProps) {
  const { meta, url } = useApp();
  const id = useId();
  const field = useRef<HTMLInputElement>(null);
  const [metric, setMetric] = useState<OutcomeId>(OUTCOMES[0]);
  const [picked, setPicked] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [unit, setUnit] = useState<TargetUnit>("percent");
  const [missing, setMissing] = useState(false);
  const [asked, setAsked] = useState<GoalSeekRequest | null>(null);
  const query = useGoalSeekQuery(url.profile, asked);

  const filters = useMemo(() => url.filters ?? {}, [url.filters]);
  const options = useMemo(() => axisOptions(meta, filters), [meta, filters]);
  // A value that a filter leaves out is no longer offered; the form falls back to its default.
  const axis =
    options.find((o) => encodeAxis(o) === picked) ?? defaultLever(options, data, OUTCOMES[0]);
  if (!axis) return null;

  const amount = parseAmount(text);
  const now =
    amount === null
      ? null
      : goalRequest(
          { metric, axis, amount, unit },
          { levers: draft, filters, useElasticity: url.get("elasticity") !== "0" },
        );
  const current = sameRequest(asked, now);
  const searching = asked !== null && query.isFetching;

  const submit = (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!now) {
      setMissing(true);
      field.current?.focus();
      return;
    }
    // The choice is kept from here on, also when the default would change.
    setPicked(encodeAxis(axis));
    if (!current) setAsked(now);
    else if (query.isError) void query.refetch();
  };

  return (
    <Panel
      title={`Goal Seek (Target ${metricLabel(meta, metric)})`}
      hint="The value of one lever that gives the change you want. The other levers of the scenario stay in force."
    >
      <form
        noValidate
        onSubmit={submit}
        aria-label="Goal seek"
        className="flex flex-wrap items-center gap-2"
      >
        <Select
          label="Target"
          value={metric}
          options={outcomesOf(data).map((o) => ({ value: o.id, label: metricLabel(meta, o.id) }))}
          onChange={(value) => {
            setMetric(OUTCOMES.find((o) => o === value) ?? OUTCOMES[0]);
          }}
        />
        <Select
          label="Lever"
          value={encodeAxis(axis)}
          options={options.map((o) => ({ value: encodeAxis(o), label: o.label }))}
          onChange={setPicked}
        />
        <span className="inline-flex items-center gap-2">
          <label htmlFor={id} className="text-sm text-ink-muted">
            Change by
          </label>
          <input
            id={id}
            ref={field}
            type="number"
            step="any"
            value={text}
            aria-invalid={missing}
            {...(missing ? { "aria-describedby": `${id}-error` } : {})}
            onChange={(e) => {
              setText(e.currentTarget.value);
              setMissing(false);
            }}
            className="h-8 w-28 rounded border border-line-strong bg-surface px-2 text-right text-sm aria-invalid:border-negative"
          />
        </span>
        <Segmented
          label="Unit of the change"
          value={unit}
          options={[
            { value: "percent", label: "%" },
            { value: "money", label: meta.currency.symbol },
          ]}
          onChange={setUnit}
        />
        {/* It stays enabled while it searches, so that the focus is not lost; the same request is
            never sent twice. */}
        <Button type="submit" variant="default" aria-busy={searching}>
          <Target aria-hidden className="size-4" />
          {searching ? "Searching…" : "Find the value"}
        </Button>
      </form>
      {missing && (
        <p id={`${id}-error`} role="alert" className="mt-2 text-sm text-negative">
          Enter the change you want as a number.
        </p>
      )}
      {asked && (
        <div className="mt-4 border-t border-line pt-4">
          {query.isError ? (
            <ErrorState error={query.error} />
          ) : query.data ? (
            <GoalSeekAnswer
              answer={query.data}
              outdated={!current || searching}
              applied={isApplied(query.data, draft)}
              onApply={() => {
                if (query.data.levers_on_step) onApply(query.data.levers_on_step);
              }}
            />
          ) : (
            <LoadingState height={80} />
          )}
        </div>
      )}
    </Panel>
  );
}
