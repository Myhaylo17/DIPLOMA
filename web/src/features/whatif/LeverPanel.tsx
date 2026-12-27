import { ChevronDown, RotateCcw } from "lucide-react";
import { Switch } from "radix-ui";
import { type ReactNode, useId, useState } from "react";
import type { LeverMeta, MetaSchema, WhatIfResponse } from "@/api/types";
import { Badge } from "@/components/Badge";
import { Panel } from "@/components/Panel";
import { Button } from "@/components/ui/button";
import { exactPercent, percent } from "@/lib/format";
import { cn } from "@/lib/utils";
import { dimensionLabel, metricLabel, useApp, valueLabel } from "@/state/appContext";
import type { Levers } from "@/state/urlState";

/** Key of a lever without a dimension: one value for everything. */
export const EVERYTHING = "*";

type ValueText = typeof valueLabel;

/** How the key of a lever is shown: the name of the value in the dimension the lever works on. */
export function keyLabel(
  meta: MetaSchema,
  leverId: string,
  key: string,
  text: ValueText = valueLabel,
): string {
  if (key === EVERYTHING) return "All";
  const by = meta.whatif?.levers.find((l) => l.id === leverId)?.by;
  return by ? text(meta, by, key) : key;
}

/** The moved levers in one line, such as `Fleet Size Δ Lviv +10%`. */
export function describeLevers(meta: MetaSchema, levers: Levers, text?: ValueText): string {
  const parts = Object.entries(levers).flatMap(([lever, values]) =>
    Object.entries(values).map(([key, v]) =>
      [
        meta.whatif?.levers.find((l) => l.id === lever)?.label ?? lever,
        ...(key === EVERYTHING ? [] : [keyLabel(meta, lever, key, text)]),
        exactPercent(v, { signed: true }),
      ].join(" "),
    ),
  );
  return parts.length > 0 ? parts.join(", ") : "Baseline";
}

interface SliderProps {
  name: string;
  /** Full name for screen readers. */
  label: string;
  lever: LeverMeta;
  value: number;
  /** What to know about this value: outside the seen range, or outside the filter. */
  note: string | null;
  /** Changes of this value seen in history, when the answer names them. */
  seen: { low: number; high: number } | null;
  onChange: (value: number) => void;
}

/** Width of the thumb of a native slider: its centre does not reach the ends of the track. */
const THUMB = 16;

/** Where a value stands on the track, as the browser places the centre of the thumb. */
export function trackPosition(value: number, min: number, max: number): string {
  const share = Math.min(1, Math.max(0, (value - min) / (max - min)));
  const shift = Math.round((0.5 - share) * THUMB * 100) / 100;
  return `calc(${Math.round(share * 1e4) / 100}% + ${shift}px)`;
}

/** Behind the slider: the range of changes seen in history, and a tick at 0 %, the baseline. */
function Track({ lever: { min, max }, seen }: Pick<SliderProps, "lever" | "seen">) {
  const at = (value: number) => trackPosition(value, min, max);
  return (
    <span aria-hidden className="pointer-events-none absolute inset-0">
      {seen && (
        <span
          data-testid="seen-range"
          className="absolute top-1/2 h-3.5 -translate-y-1/2 rounded-sm border border-accent/40 bg-accent/15"
          style={{ left: at(seen.low), right: `calc(100% - (${at(seen.high)}))` }}
        />
      )}
      {min < 0 && max > 0 && (
        <span
          data-testid="zero-tick"
          className="absolute inset-y-0.5 w-0.5 -translate-x-1/2 rounded-full bg-line-strong"
          style={{ left: at(0) }}
        />
      )}
    </span>
  );
}

function Slider({ name, label, lever, value, note, seen, onChange }: SliderProps) {
  const id = useId();
  const { min, max, step } = lever;
  const shown = String(Math.round(value * 1000) / 10);
  /** Text while the field is edited: "-" and "" are steps on the way to a number. */
  const [typing, setTyping] = useState<string | null>(null);
  const set = (next: number) => {
    if (Number.isFinite(next)) onChange(Math.min(max, Math.max(min, Number(next.toFixed(4)))));
  };
  return (
    <div className="py-0.5">
      <div className="grid grid-cols-[minmax(0,6.75rem)_minmax(5rem,1fr)_4.75rem] items-center gap-2">
        <span aria-hidden className={cn("truncate text-sm", value !== 0 && "font-medium")}>
          {name}
        </span>
        <span className="relative flex h-6 items-center">
          <Track lever={lever} seen={seen} />
          <input
            type="range"
            aria-label={label}
            aria-valuetext={exactPercent(value, { signed: true })}
            {...(note ? { "aria-describedby": id } : {})}
            min={min}
            max={max}
            step={step}
            value={value}
            onChange={(e) => {
              set(e.currentTarget.valueAsNumber);
            }}
            className="relative m-0 h-6 w-full accent-accent"
          />
        </span>
        <span className="flex items-center gap-1">
          <input
            type="number"
            aria-label={`${label}, percent`}
            min={min * 100}
            max={max * 100}
            step={step * 100}
            value={typing ?? shown}
            onChange={(e) => {
              setTyping(e.currentTarget.value);
              set(e.currentTarget.valueAsNumber / 100);
            }}
            onBlur={() => {
              setTyping(null);
            }}
            className={cn(
              "h-7 w-14 rounded border border-line-strong/60 bg-surface px-1.5 text-right text-sm",
              value !== 0 && "border-accent font-medium",
            )}
          />
          <span aria-hidden className="text-xs text-ink-muted">
            %
          </span>
        </span>
      </div>
      {note && (
        <p id={id} className="pl-[7.25rem] text-xs text-warning">
          {note}
        </p>
      )}
    </div>
  );
}

function LeverGroup({
  lever,
  defaultOpen,
  moved,
  children,
}: {
  lever: LeverMeta;
  defaultOpen: boolean;
  moved: number;
  children: ReactNode;
}) {
  const { meta } = useApp();
  const [open, setOpen] = useState(defaultOpen);
  // A lever moved from outside (a cell of the map) must not stay behind a closed group.
  const [seen, setSeen] = useState(moved);
  if (moved !== seen) {
    setSeen(moved);
    if (moved > 0) setOpen(true);
  }
  const outcomes = new Set((meta.whatif?.levers ?? []).flatMap((l) => l.affects));
  // Worth a tag only when the lever leaves some outcome alone (KB §6.5).
  const partial = lever.affects.length < outcomes.size;
  return (
    <details
      open={open}
      onToggle={(e) => {
        setOpen(e.currentTarget.open);
      }}
      className="group border-b border-line last:border-b-0"
    >
      <summary className="flex list-none items-center gap-2 px-4 py-2.5 hover:bg-accent-tint/50">
        <ChevronDown
          aria-hidden
          className="size-4 -rotate-90 text-ink-muted transition-transform group-open:rotate-0"
        />
        <span className="font-medium">{lever.label}</span>
        {lever.by && (
          <span className="text-xs text-ink-muted">
            by {dimensionLabel(meta, lever.by).toLowerCase()}
          </span>
        )}
        <span className="ml-auto flex gap-1.5">
          {partial && (
            <Badge>Affects {lever.affects.map((id) => metricLabel(meta, id)).join(", ")}</Badge>
          )}
          {moved > 0 && <Badge tone="accent">{moved} moved</Badge>}
        </span>
      </summary>
      <div className="px-4 pb-3">{children}</div>
    </details>
  );
}

interface LeverPanelProps {
  draft: Levers;
  extrapolation: WhatIfResponse["extrapolation"];
  useElasticity: boolean;
  onMove: (lever: string, key: string, value: number) => void;
  onReset: () => void;
  onElasticity: (on: boolean) => void;
}

export function LeverPanel({
  draft,
  extrapolation,
  useElasticity,
  onMove,
  onReset,
  onElasticity,
}: LeverPanelProps) {
  const { meta, url } = useApp();
  const levers = meta.whatif?.levers ?? [];
  const elasticityId = useId();

  const keysOf = (lever: LeverMeta): string[] => {
    if (lever.by === null) return [EVERYTHING];
    const all = meta.dimensions.find((d) => d.id === lever.by)?.values ?? [];
    const kept = url.filters?.[lever.by];
    // A moved lever stays on screen when a filter leaves its value out: it is still in the link.
    return kept ? all.filter((v) => kept.includes(v) || (draft[lever.id]?.[v] ?? 0) !== 0) : all;
  };
  const isFilteredOut = (lever: LeverMeta, key: string) => {
    const kept = lever.by === null ? undefined : url.filters?.[lever.by];
    return kept !== undefined && !kept.includes(key);
  };
  const movedIn = (lever: LeverMeta) =>
    Object.values(draft[lever.id] ?? {}).filter((v) => v !== 0).length;
  const anyMoved = levers.some((l) => movedIn(l) > 0);

  return (
    <Panel
      title="Levers"
      hint="Change against the last 12 months. 0 % is the baseline."
      bodyClassName="p-0"
      actions={
        <Button onClick={onReset} disabled={!anyMoved}>
          <RotateCcw aria-hidden className="size-4" /> Reset to Baseline
        </Button>
      }
    >
      <div className="flex items-start gap-3 border-b border-line px-4 py-3">
        <Switch.Root
          id={elasticityId}
          checked={useElasticity}
          onCheckedChange={onElasticity}
          className="mt-0.5 inline-flex h-5 w-9 shrink-0 items-center rounded-full border border-line-strong bg-line-strong p-0.5 data-[state=checked]:border-accent data-[state=checked]:bg-accent"
        >
          <Switch.Thumb className="block size-3.5 rounded-full bg-white transition-transform data-[state=checked]:translate-x-4" />
        </Switch.Root>
        <label htmlFor={elasticityId} className="text-sm">
          Customers react to the rate
          <span className="block text-xs text-ink-muted">
            {useElasticity
              ? "Volume follows the estimated elasticity."
              : "Off: volume stays the same whatever the rate."}
          </span>
        </label>
      </div>
      {levers.map((lever, i) => {
        const moved = movedIn(lever);
        return (
          <LeverGroup
            key={lever.id}
            lever={lever}
            moved={moved}
            defaultOpen={i === 0 || moved > 0 || lever.by === null}
          >
            {keysOf(lever).map((key) => {
              const name = keyLabel(meta, lever.id, key);
              const history = extrapolation.find((x) => x.lever === lever.id && x.key === key);
              const risk = history?.extrapolation ? history : null;
              return (
                <Slider
                  key={key}
                  name={name}
                  label={`${lever.label}, ${name}`}
                  lever={lever}
                  value={draft[lever.id]?.[key] ?? 0}
                  note={
                    isFilteredOut(lever, key)
                      ? "Not in the selected filter: no effect."
                      : risk
                        ? `Seen in history: ${percent(risk.range_low.value, { signed: true })} to ${percent(risk.range_high.value, { signed: true })}`
                        : null
                  }
                  seen={
                    history
                      ? { low: history.range_low.value, high: history.range_high.value }
                      : null
                  }
                  onChange={(value) => {
                    onMove(lever.id, key, value);
                  }}
                />
              );
            })}
            {extrapolation.some((x) => x.lever === lever.id) && (
              <p className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-muted">
                <span className="inline-flex items-center gap-1.5">
                  <i className="h-3 w-5 rounded-sm border border-accent/40 bg-accent/15" /> changes
                  seen in history
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <i className="h-3.5 w-0.5 rounded-full bg-line-strong" /> 0%, the baseline
                </span>
              </p>
            )}
          </LeverGroup>
        );
      })}
    </Panel>
  );
}
