/** Where the upload wizard stands. It outlives the window: closing it loses nothing typed. */
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ingestJobKey } from "@/api/ownData";
import { isFinished } from "@/api/queries";
import type { IngestJob, IngestUpload } from "@/api/types";
import { type Draft, draftOf } from "./mapping";

export interface BuildJob {
  id: string;
  workspaceId: string;
  name: string;
}

interface WizardState {
  step: 0 | 1 | 2;
  draft: Draft | null;
  job: BuildJob | null;
  /** When the window was closed over a running build, in ms. */
  leftAt: number | null;
  /** Why the wizard is back at the first step. */
  notice: string | null;
}

const START: WizardState = { step: 0, draft: null, job: null, leftAt: null, notice: null };

export function useWizard() {
  const client = useQueryClient();
  const [state, setState] = useState(START);
  const jobStatus = (id: string) => client.getQueryData<IngestJob>(ingestJobKey(id));
  return {
    ...state,
    restart: (notice: string | null = null) => {
      setState({ ...START, notice });
    },
    accept: (upload: IngestUpload) => {
      setState({ ...START, step: 1, draft: draftOf(upload) });
    },
    edit: (change: Partial<Draft>) => {
      setState((old) => (old.draft ? { ...old, draft: { ...old.draft, ...change } } : old));
    },
    started: (job: BuildJob) => {
      setState((old) => ({ ...old, step: 2, job }));
    },
    changeMapping: () => {
      setState((old) => ({ ...old, step: 1, job: null }));
    },
    /** The window closes. A finished workspace is done with; everything else waits. */
    leave: () => {
      setState((old) => {
        if (old.step === 0) return START;
        if (old.step === 1 || !old.job) return old;
        const job = jobStatus(old.job.id);
        if (job?.status === "succeeded") return START;
        return isFinished(job) ? old : { ...old, leftAt: Date.now() };
      });
    },
    /** The window opens again; `ready` when the workspace left behind is in the list by now. */
    resume: (ready: boolean) => {
      setState((old) => (ready ? START : { ...old, leftAt: null }));
    },
  };
}

export type Wizard = ReturnType<typeof useWizard>;
