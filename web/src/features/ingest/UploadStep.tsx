/** Step 1: one file, checked here as far as possible and then read by the server. */
import { Download, FileUp, LoaderCircle, ShieldCheck } from "lucide-react";
import { type DragEvent, useEffect, useId, useRef, useState } from "react";
import { ApiError, SAMPLE_URL } from "@/api/client";
import { useUploadFile } from "@/api/queries";
import type { IngestLimits, IngestUpload } from "@/api/types";
import { Button } from "@/components/ui/button";
import { count, fileSize } from "@/lib/format";
import { cn } from "@/lib/utils";
import { orList } from "./mapping";
import { Refusal, StepHeading } from "./parts";

/** Why the server would refuse the file, known before anything is sent. */
export function refusalOf(files: File[], limits: IngestLimits): string | null {
  const [file, ...more] = files;
  if (!file) return "This is not a file. Choose a file from your computer.";
  if (more.length > 0) return "Choose one file at a time.";
  const name = file.name.toLowerCase();
  if (!limits.extensions.some((e) => name.endsWith(e.toLowerCase()))) {
    return `“${file.name}” cannot be read. Save it as ${orList(limits.extensions)} and choose it again.`;
  }
  if (file.size > limits.max_bytes) {
    const [size, limit] = [fileSize(file.size), fileSize(limits.max_bytes)];
    const says = size === limit ? "is just over the limit of" : `has ${size}; the limit is`;
    return `“${file.name}” ${says} ${limit}. Choose a file with fewer rows or columns.`;
  }
  return null;
}

/**
 * What the file dialog offers. Some systems know only the last part of a name, so `.csv.gz` also
 * stands there as `.gz`; what is chosen is checked again.
 */
export const dialogTypes = (extensions: string[]): string =>
  [...new Set(extensions.flatMap((e) => [e, e.slice(e.lastIndexOf("."))]))].join(",");

/** A file dropped beside the zone would replace the application in the browser tab. */
function useNoStrayDrops() {
  useEffect(() => {
    const stop = (event: Event) => {
      event.preventDefault();
    };
    window.addEventListener("dragover", stop);
    window.addEventListener("drop", stop);
    return () => {
      window.removeEventListener("dragover", stop);
      window.removeEventListener("drop", stop);
    };
  }, []);
}

/** Errors that say nothing about the file: the same one may be sent again. */
const isPassing = (error: unknown): boolean =>
  error instanceof ApiError && (error.status === 0 || error.status === 429 || error.status >= 500);

interface UploadStepProps {
  limits: IngestLimits;
  /** Why the wizard came back here. */
  notice: string | null;
  onAccepted: (upload: IngestUpload) => void;
}

export function UploadStep({ limits, notice, onAccepted }: UploadStepProps) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const sending = useRef<AbortController | null>(null);
  const { mutate, reset, isPending, error, variables } = useUploadFile();
  const [refusal, setRefusal] = useState(notice);
  const [over, setOver] = useState(false);
  useNoStrayDrops();
  // Closing the window stops the upload.
  useEffect(() => () => sending.current?.abort(), []);

  const send = (file: File) => {
    const controller = new AbortController();
    sending.current?.abort();
    sending.current = controller;
    mutate({ file, signal: controller.signal }, { onSuccess: onAccepted });
  };
  const choose = (files: File[]) => {
    const reason = refusalOf(files, limits);
    setRefusal(reason);
    reset();
    const [file] = files;
    if (reason === null && file) send(file);
  };
  const drag = (inside: boolean) => (event: DragEvent) => {
    event.preventDefault();
    setOver(inside);
  };
  const shown = refusal ?? error;
  const compact = limits.formats.filter((f) => f.compact).map((f) => f.extension);

  return (
    <div className="space-y-4">
      <div>
        <StepHeading>Choose a file</StepHeading>
        <p className="mt-1 max-w-prose text-ink-muted">
          The file needs one row per record, with at least a date, a segment to group by and a
          value.
        </p>
      </div>
      {shown && !isPending && (
        <Refusal id={`${id}-error`} error={shown}>
          {variables && isPassing(error) && (
            <Button
              onClick={() => {
                send(variables.file);
              }}
            >
              Try again
            </Button>
          )}
        </Refusal>
      )}
      <div role="status">
        {isPending && (
          <div className="flex min-h-44 flex-col items-center justify-center gap-2 rounded-card border border-line bg-sunken px-4 py-6 text-center">
            <LoaderCircle aria-hidden className="size-6 animate-spin text-accent" />
            <p className="font-medium wrap-anywhere">
              Reading “{variables.file.name}” ({fileSize(variables.file.size)})
            </p>
            <p className="text-ink-muted">
              The server looks for dates, numbers and text in the columns.
            </p>
            <Button
              onClick={() => {
                sending.current?.abort();
                reset();
              }}
            >
              Cancel
            </Button>
          </div>
        )}
      </div>
      {!isPending && (
        <button
          type="button"
          aria-describedby={`${id}-limits${shown ? ` ${id}-error` : ""}`}
          onClick={() => input.current?.click()}
          onDragEnter={drag(true)}
          onDragOver={drag(true)}
          onDragLeave={drag(false)}
          onDrop={(event) => {
            drag(false)(event);
            choose([...event.dataTransfer.files]);
          }}
          className={cn(
            "flex min-h-44 w-full flex-col items-center justify-center gap-1 rounded-card border-2 px-4 py-6 text-center",
            over
              ? "border-solid border-accent bg-accent-tint"
              : "border-dashed border-line-strong/60 bg-sunken hover:border-accent hover:bg-accent-tint",
          )}
        >
          {/* The pointer stays over the zone and not over its text, or the zone would flicker. */}
          <span className="pointer-events-none flex flex-col items-center gap-1">
            <FileUp aria-hidden className="mb-1 size-7 text-accent" />
            <span className="font-medium">
              {over ? "Release to upload the file" : "Drop a file here or choose one"}
            </span>
            <span className="text-ink-muted">{limits.extensions.join("  ")}</span>
          </span>
        </button>
      )}
      <input
        ref={input}
        type="file"
        hidden
        aria-label="File to upload"
        accept={dialogTypes(limits.extensions)}
        onChange={(event) => {
          const files = [...(event.currentTarget.files ?? [])];
          // The same file can be chosen again after it was corrected.
          event.currentTarget.value = "";
          if (files.length > 0) choose(files);
        }}
      />
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-2">
        <div id={`${id}-limits`} className="max-w-prose space-y-1 text-xs text-ink-muted">
          <p>
            Up to {fileSize(limits.max_bytes)}, {count(limits.max_rows, "row")} and{" "}
            {count(limits.max_columns, "column")}. The dates must cover at least{" "}
            {count(limits.min_months, "complete month")}. A segment can have up to{" "}
            {count(limits.max_segment_values, "value")}.
          </p>
          {compact.length > 0 && (
            <p>
              For more than {count(limits.compact_from_rows, "row")} use {orList(compact)}: such a
              file is several times smaller than plain text, so it arrives sooner.
            </p>
          )}
        </div>
        <a
          href={SAMPLE_URL}
          download
          className="inline-flex items-center gap-1.5 rounded-xs font-medium text-accent hover:underline"
        >
          <Download aria-hidden className="size-4" />
          Download sample CSV
        </a>
      </div>
      <p className="flex gap-2 border-t border-line pt-3 text-xs text-ink-muted">
        <ShieldCheck aria-hidden className="size-4 shrink-0" />
        <span>
          The base data set is protected and never changes. Each upload gets a workspace of its own.
          On a hosted demo, everyone who can open the application sees the workspaces, and a restart
          may remove them: do not upload confidential data.
        </span>
      </p>
    </div>
  );
}
