/** Step 2: which column is what. The pipeline starts only when nothing is open or contradictory. */
import { useId, useRef } from "react";
import { ApiError, hasCode } from "@/api/client";
import { useRunIngest } from "@/api/queries";
import type { IngestUpload } from "@/api/types";
import { Button } from "@/components/ui/button";
import { count, fileSize } from "@/lib/format";
import {
  dateColumn,
  type Draft,
  groupField,
  problemsOf,
  requestOf,
  WORKSPACE_NAME,
} from "./mapping";
import { MappingTable } from "./MappingTable";
import { Actions, Refusal, StepHeading } from "./parts";
import { PreviewTable } from "./PreviewTable";
import { SettingsFields } from "./SettingsFields";
import type { BuildJob } from "./useWizard";

const DELIMITERS: Record<string, string> = {
  ",": "comma",
  ";": "semicolon",
  "\t": "tab",
  "|": "vertical bar",
};

/** How the server has read the file, in one line. */
function factsOf(upload: IngestUpload): string {
  const { delimiter } = upload;
  return [
    upload.file_name,
    fileSize(upload.size_bytes),
    count(upload.rows, "row"),
    count(upload.columns.length, "column"),
    ...(delimiter === null ? [] : [`separated by ${DELIMITERS[delimiter] ?? `“${delimiter}”`}`]),
    ...(upload.format.startsWith("csv") && upload.decimal_separators.length === 1
      ? [`decimal ${upload.decimal_separator === "," ? "comma" : "point"}`]
      : []),
  ].join(" · ");
}

const isNameRefused = (error: unknown): boolean =>
  hasCode(error, "duplicate_workspace_name", "invalid_workspace_name");

const namedTargets = (error: Error | null): string[] => {
  const targets = error instanceof ApiError ? error.details["targets"] : undefined;
  return Array.isArray(targets) ? targets.filter((t): t is string => typeof t === "string") : [];
};

interface MapStepProps {
  draft: Draft;
  onEdit: (change: Partial<Draft>) => void;
  onStarted: (job: BuildJob) => void;
  /** The server no longer has the file. */
  onExpired: (reason: string) => void;
  onBack: () => void;
}

export function MapStep({ draft, onEdit, onStarted, onExpired, onBack }: MapStepProps) {
  const id = useId();
  const idOf = (field: string) => `${id}-${field}`;
  const run = useRunIngest();
  // A second Enter before the first is drawn must not start a second build.
  const running = useRef(false);
  const { upload } = draft;
  const problems = problemsOf(draft);
  const [first] = problems;
  const nameRefused = isNameRefused(run.error);

  const edit = (change: Partial<Draft>) => {
    onEdit(change);
    if (run.isError) run.reset();
  };
  const focusOn = (field: string) => {
    const control = document.getElementById(idOf(field));
    control?.focus({ preventScroll: true });
    // The browser would stop at the edge, where the buttons of the step cover the field.
    control?.scrollIntoView({ block: "center" });
  };
  const submit = () => {
    if (running.current) return;
    if (first) {
      const inGroup = upload.targets.find((t) => t.one_of && groupField(t.one_of) === first.field);
      focusOn(inGroup?.id ?? first.field);
      return;
    }
    running.current = true;
    run.mutate(requestOf(draft), {
      onSuccess: (job) => {
        onStarted({ id: job.job_id, workspaceId: job.workspace_id, name: draft.name.trim() });
      },
      onError: (error) => {
        if (hasCode(error, "unknown_upload")) onExpired(error.message);
        else if (isNameRefused(error)) focusOn(WORKSPACE_NAME);
      },
      onSettled: () => {
        running.current = false;
      },
    });
  };

  return (
    <div className="space-y-5">
      <div>
        <StepHeading>Map the columns</StepHeading>
        <p className="mt-1 text-xs wrap-anywhere text-ink-muted">{factsOf(upload)}</p>
      </div>
      <MappingTable
        draft={draft}
        problems={problems}
        refused={namedTargets(run.error)}
        idOf={idOf}
        onChange={(mapping) => {
          const old = dateColumn(draft)?.column.name;
          const next = dateColumn({ ...draft, mapping })?.column.name;
          // A format chosen for one column says nothing about another.
          edit({ mapping, ...(old === next ? {} : { dateFormat: "" }) });
        }}
      />
      <SettingsFields
        draft={draft}
        problems={problems}
        nameRefusal={nameRefused && run.error ? run.error.message : null}
        idOf={idOf}
        onEdit={edit}
        onSubmit={submit}
      />
      <PreviewTable draft={draft} />
      {run.error && !nameRefused && <Refusal error={run.error} />}
      <Actions>
        <Button size="default" onClick={onBack} disabled={run.isPending}>
          Choose another file
        </Button>
        {/* Every problem also stands at its field; here is the first, next to what it holds up. */}
        <p
          id={idOf("blockers")}
          role="status"
          className="min-w-0 text-xs wrap-anywhere text-negative max-sm:order-first max-sm:w-full sm:flex-1 sm:text-right"
        >
          {first && `${first.label}: ${first.text}`}
          {problems.length > 1 && ` (1 of ${problems.length})`}
        </p>
        <Button
          variant="default"
          size="default"
          // Not `disabled`: the button stays reachable and leads to the first field to correct.
          aria-disabled={problems.length > 0 || run.isPending}
          aria-describedby={problems.length > 0 ? idOf("blockers") : undefined}
          className="aria-disabled:opacity-50"
          onClick={submit}
        >
          {run.isPending ? "Starting…" : "Build workspace"}
        </Button>
      </Actions>
    </div>
  );
}
