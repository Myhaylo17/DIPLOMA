/** Step 3: the pipeline at work, and what to do when it has ended. */
import { CircleCheck, CircleX } from "lucide-react";
import { hasCode } from "@/api/client";
import { isFinished, useIngestJobQuery } from "@/api/queries";
import type { IngestJob } from "@/api/types";
import { LoadingState } from "@/components/QueryState";
import { Button } from "@/components/ui/button";
import { JobReport } from "./JobReport";
import { Actions, Refusal, StepHeading } from "./parts";
import type { BuildJob } from "./useWizard";

/** Where the build stands, in one sentence that is read out when it changes. */
function Progress({ job, name }: { job: IngestJob; name: string }) {
  const at = job.stages.findIndex((s) => s.id === job.stage);
  const stage = job.stages[at];
  switch (job.status) {
    case "succeeded":
      return (
        <p className="flex gap-2 font-medium text-positive">
          <CircleCheck aria-hidden className="size-5 shrink-0" />
          <span className="min-w-0 wrap-anywhere">“{name}” is ready.</span>
        </p>
      );
    case "failed":
      return (
        <p className="flex gap-2 font-medium text-negative">
          <CircleX aria-hidden className="size-5 shrink-0" />
          <span className="min-w-0 wrap-anywhere">“{name}” could not be built.</span>
        </p>
      );
    case "queued":
      return <p>Another build runs first. This one starts when it has finished.</p>;
    case "running":
      return (
        <p>
          {stage
            ? `Stage ${at + 1} of ${job.stages.length}: ${stage.label}`
            : "The build is starting."}
        </p>
      );
  }
}

interface BuildStepProps {
  job: BuildJob;
  onOpen: () => void;
  onDelete: () => void;
  onChangeMapping: () => void;
  onRestart: () => void;
}

export function BuildStep({ job, onOpen, onDelete, onChangeMapping, onRestart }: BuildStepProps) {
  const { data, error } = useIngestJobQuery(job.id);

  if (hasCode(error, "unknown_job")) {
    return (
      <div className="space-y-5">
        <StepHeading>Build &amp; verify</StepHeading>
        <Refusal error={error ?? ""} />
        <p>
          The server no longer knows this build. If it had finished, its workspace is in the Dataset
          list. Otherwise upload the file again.
        </p>
        <Actions>
          <Button variant="default" size="default" onClick={onRestart}>
            Choose a file
          </Button>
        </Actions>
      </div>
    );
  }
  return (
    <div className="space-y-5">
      <StepHeading>Build &amp; verify</StepHeading>
      <div role="status">{data && <Progress job={data} name={job.name} />}</div>
      {error && (
        <Refusal error={error}>
          <p>This window keeps asking.</p>
        </Refusal>
      )}
      {data?.error && <Refusal error={data.error.message} />}
      {data ? <JobReport job={data} /> : !error && <LoadingState height={120} />}
      {!isFinished(data) && (
        <p className="text-xs text-ink-muted">
          You can close this window: the build goes on, and the workspace appears in the Dataset
          list when it is ready.
        </p>
      )}
      {data?.status === "succeeded" && (
        <Actions>
          <Button size="default" onClick={onDelete}>
            Delete workspace
          </Button>
          <Button variant="default" size="default" onClick={onOpen}>
            Open workspace
          </Button>
        </Actions>
      )}
      {data?.status === "failed" && (
        <Actions>
          <Button size="default" onClick={onRestart}>
            Choose another file
          </Button>
          <Button variant="default" size="default" onClick={onChangeMapping}>
            Change mapping
          </Button>
        </Actions>
      )}
    </div>
  );
}
