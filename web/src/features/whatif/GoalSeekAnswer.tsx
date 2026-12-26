import { Info } from "lucide-react";
import type { ReactNode } from "react";
import type { GoalSeekResponse, Num as NumValue } from "@/api/types";
import { Badge, type Tone } from "@/components/Badge";
import { Notices } from "@/components/Notices";
import { Num } from "@/components/Num";
import { Button } from "@/components/ui/button";
import { exactPercent, percent } from "@/lib/format";
import { metricLabel, useApp } from "@/state/appContext";
import { Extrapolated } from "./Extrapolated";
import { isExtrapolated } from "./goalSeek";
import { axisName } from "./surface";

const STATUS: Record<GoalSeekResponse["status"], { label: string; tone: Tone }> = {
  solved: { label: "Found", tone: "accent" },
  unreachable: { label: "Out of reach", tone: "neutral" },
  refused: { label: "No answer", tone: "neutral" },
};

/** Said by the hatched box, with the range. */
const SAID = "extrapolation_risk";

const signed = (v: number) => percent(v, { signed: true });
const precise = (v: number) => percent(v, { signed: true, digits: 2 });
const step = (v: number) => exactPercent(v, { signed: true });

/** A lever value: a fraction shown as a signed percentage. */
function LeverValue({
  num,
  text,
  label,
}: {
  num: NumValue | null;
  text: (value: number) => string;
  label: string;
}) {
  return num && <Num num={num} text={text(num.value)} label={label} />;
}

function Figure({ name, children }: { name: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-xs text-ink-muted">{name}</dt>
      <dd className="text-base font-semibold">{children}</dd>
    </div>
  );
}

function Observed({ answer }: { answer: GoalSeekResponse }) {
  const { observed_low: low, observed_high: high } = answer;
  if (!low || !high) return null;
  const range = (
    <>
      <LeverValue num={low} text={signed} label="Lowest seen change" /> to{" "}
      <LeverValue num={high} text={signed} label="Highest seen change" />
    </>
  );
  if (!isExtrapolated(answer)) {
    return <p className="text-sm text-ink-muted">Inside the changes seen in history: {range}.</p>;
  }
  return (
    <Extrapolated className="py-2">
      <p className="mt-1 text-sm">
        Seen in history: {range}.{" "}
        {!answer.extrapolation && "The exact value is inside this range, the slider step is not. "}
        The interval after applying the answer does not cover this risk.
      </p>
    </Extrapolated>
  );
}

function Ceiling({ answer }: { answer: GoalSeekResponse }) {
  if (!answer.capped) return null;
  return (
    <p className="text-sm">
      The ceiling of the model
      {answer.u_cap && (
        <>
          {" "}
          (<Num num={answer.u_cap} unit="share" digits={0} label="Ceiling of the model" />)
        </>
      )}{" "}
      cuts the volume in{" "}
      <Num num={answer.cells_capped} unit="count" label="Segment-months at the ceiling" /> of the{" "}
      <Num num={answer.cells} unit="count" label="Segment-months of the lever" /> segment-months of
      this lever.
    </p>
  );
}

/** The figures of a solved search: the exact value, and the slider step that can be set. */
function Solved({ answer, label }: { answer: GoalSeekResponse; label: string }) {
  return (
    <>
      <dl className="grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-4">
        <Figure name="Exact lever value">
          <LeverValue num={answer.value} text={precise} label="Exact lever value" />
        </Figure>
        <Figure name={`Target Δ ${label}`}>
          <Num num={answer.target} unit="money" compact signed label={`Target Δ ${label}`} />
        </Figure>
        <Figure name="Nearest slider step">
          <LeverValue num={answer.value_on_step} text={step} label="Nearest slider step" />
        </Figure>
        <Figure name={`Δ ${label} on that step`}>
          <Num
            num={answer.achieved_on_step}
            unit="money"
            compact
            signed
            label={`Δ ${label} on that step`}
          />
        </Figure>
      </dl>
      <Observed answer={answer} />
      <Ceiling answer={answer} />
    </>
  );
}

/** The change that can be reached, and the lever values at both ends of it. */
function Reachable({ answer, label }: { answer: GoalSeekResponse; label: string }) {
  const end = (change: NumValue | null, at: NumValue | null, name: string) => (
    <>
      <Num num={change} unit="money" compact signed label={`${name} Δ ${label}`} /> at{" "}
      <LeverValue num={at} text={precise} label={`Lever value of the ${name.toLowerCase()} Δ`} />
    </>
  );
  return (
    <p className="max-w-prose text-sm">
      The target is{" "}
      <Num num={answer.target} unit="money" compact signed label={`Target Δ ${label}`} />. Between
      the slider limits (
      <LeverValue num={answer.range_low} text={step} label="Lower slider limit" /> to{" "}
      <LeverValue num={answer.range_high} text={step} label="Upper slider limit" />) the change of{" "}
      {label} runs from {end(answer.reachable_low, answer.reachable_low_at, "Smallest")} to{" "}
      {end(answer.reachable_high, answer.reachable_high_at, "Largest")}.
    </p>
  );
}

interface GoalSeekAnswerProps {
  answer: GoalSeekResponse;
  /** The inputs, the levers or the filters on screen are not the ones it was computed for. */
  outdated: boolean;
  /** The sliders already stand at the slider step of the answer. */
  applied: boolean;
  onApply: () => void;
}

export function GoalSeekAnswer({ answer, outdated, applied, onApply }: GoalSeekAnswerProps) {
  const { meta } = useApp();
  const { label: status, tone } = STATUS[answer.status];
  const name = axisName(meta, answer.lever, answer.key);
  const label = metricLabel(meta, answer.metric);
  const set = step(answer.value_on_step?.value ?? 0);
  const usable = answer.status === "solved" && !outdated;
  return (
    <div className="space-y-3">
      {/* The answer in one sentence; the figures below it are not read out one by one. */}
      <div role="status" className="space-y-1.5">
        <p className="flex flex-wrap items-center gap-2">
          <Badge tone={tone}>{status}</Badge>
          {outdated && <Badge tone="warning">Outdated</Badge>}
          <span className="font-medium">
            {name}, target for {label}
          </span>
        </p>
        {outdated && (
          <p className="text-sm text-warning">
            The inputs, the levers or the filters are no longer those of this answer. Find the value
            again to use it.
          </p>
        )}
        <p className="flex max-w-prose gap-1.5 text-sm">
          {answer.status === "refused" && (
            <Info aria-hidden className="mt-0.5 size-4 shrink-0 text-ink-muted" />
          )}
          {answer.message}
        </p>
      </div>
      {answer.status === "solved" && <Solved answer={answer} label={label} />}
      {answer.status === "unreachable" && <Reachable answer={answer} label={label} />}
      {answer.status === "refused" ? (
        <p className="max-w-prose text-xs text-ink-muted">
          This is a limit of the data or of the model, not a fault in the request.
        </p>
      ) : (
        <Notices notices={answer.notices.filter((n) => n.code !== SAID)} />
      )}
      {usable && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <Button variant="default" onClick={onApply}>
            Apply to sliders
          </Button>
          <p className="min-w-0 flex-1 basis-60 text-xs text-ink-muted">
            Sets {name} to {set}. The answer is a point estimate; its interval appears in the cards
            above after you apply it.
          </p>
        </div>
      )}
      <p role="status" className="text-sm font-medium text-accent">
        {usable && applied && `The sliders stand at this answer: ${name} ${set}.`}
      </p>
    </div>
  );
}
