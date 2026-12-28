/** The one place where the data set of the application is chosen, added and removed (ADR-0026). */
import { useQueryClient } from "@tanstack/react-query";
import { Layers, Trash2, Upload } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { dropProfile, useWorkspacesQuery } from "@/api/queries";
import type { MetaSchema, Workspace } from "@/api/types";
import { Select, type SelectOption } from "@/components/Select";
import { NO_SCOPE, type UrlState } from "@/state/urlState";
import { DeleteWorkspace } from "./DeleteWorkspace";
import { UploadWizard } from "./UploadWizard";
import { useWizard } from "./useWizard";

type Profiles = MetaSchema["profiles"];

/** Protected data sets, then uploads; the one on screen is in the list whatever the API says. */
function optionsOf(
  workspaces: Workspace[] | undefined,
  profiles: Profiles,
  current: Profiles[number] | undefined,
): SelectOption[] {
  const options: SelectOption[] = workspaces
    ? [...workspaces.filter((w) => w.readonly), ...workspaces.filter((w) => !w.readonly)].map(
        (w) => ({ value: w.id, label: w.name, hint: w.readonly ? "Protected" : "Uploaded" }),
      )
    : profiles.map((p) => ({ value: p.id, label: p.label }));
  if (current && !options.some((o) => o.value === current.id)) {
    options.push({ value: current.id, label: current.label });
  }
  return options;
}

const BUTTON =
  "flex h-9 w-full items-center gap-2 rounded border border-nav-muted/50 px-2.5 text-sm text-nav-text hover:bg-nav-raised hover:text-white focus-visible:outline-nav-active max-xl:justify-center max-xl:px-0";

interface DatasetPanelProps {
  meta: MetaSchema | undefined;
  /** Every built-in profile there is, also when the chosen one has no data. */
  profiles: Profiles;
  url: UrlState;
}

interface Named {
  id: string;
  name: string;
}

export function DatasetPanel({ meta, profiles, url }: DatasetPanelProps) {
  const client = useQueryClient();
  const wizard = useWizard();
  const [dialog, setDialog] = useState<"wizard" | "delete" | null>(null);
  const [doomed, setDoomed] = useState<(Named & { fromWizard: boolean }) | null>(null);
  const [gone, setGone] = useState<Named | null>(null);
  /** The button that opened the window. */
  const [opener, setOpener] = useState<"wizard" | "delete">("wizard");
  const uploadButton = useRef<HTMLButtonElement>(null);
  const deleteButton = useRef<HTMLButtonElement>(null);

  const { job, leftAt } = wizard;
  const pending = job && leftAt !== null ? { workspaceId: job.workspaceId, since: leftAt } : null;
  const query = useWorkspacesQuery(pending);
  const list = query.data?.workspaces;
  const ready = Boolean(list?.some((w) => w.id === job?.workspaceId));

  const currentId = meta?.profile.id ?? url.profile ?? "";
  const current = meta?.profile ?? profiles.find((p) => p.id === currentId);
  const active = list?.find((w) => w.id === currentId);

  // Only when no page asks about it any more: an answer dropped earlier would be asked for again.
  useEffect(() => {
    if (gone && url.profile !== gone.id) dropProfile(client, gone.id);
  }, [client, gone, url.profile]);

  /** Another data set has other metrics, dimensions and dates: start from its defaults. */
  const show = (profile: string | undefined, replace = false) => {
    setGone(null);
    url.patch({ ...NO_SCOPE, profile }, { replace });
  };

  /** Back to the button that opened the window, unless one window has replaced the other. */
  const returnFocus = (event: Event) => {
    event.preventDefault();
    if (document.querySelector("[role=dialog],[role=alertdialog]")) return;
    // The button for deleting is gone together with the workspace.
    const target = opener === "delete" ? deleteButton.current : null;
    (target ?? uploadButton.current)?.focus({ preventScroll: true });
  };

  let message = "";
  if (gone) message = `“${gone.name}” was deleted.`;
  else if (pending && job && job.workspaceId !== currentId) {
    message = ready
      ? `“${job.name}” is ready. Choose it in the list.`
      : `The build of “${job.name}” was started. “Upload dataset” shows how it goes.`;
  }

  return (
    <div className="mb-3 border-y border-nav-raised px-4 py-3 max-xl:px-2">
      <p aria-hidden className="mb-1 text-xs text-nav-muted max-xl:hidden">
        Dataset
      </p>
      <Select
        label="Dataset"
        variant="nav"
        icon={Layers}
        value={currentId}
        options={optionsOf(list, profiles, current)}
        onChange={(profile) => {
          show(profile);
        }}
      />
      {meta && (
        <p className="mt-2 inline-block rounded-sm border border-nav-muted/50 px-1.5 py-0.5 text-xs max-xl:hidden">
          {meta.profile.data_label}
        </p>
      )}
      <div className="mt-2 space-y-2">
        <button
          ref={uploadButton}
          type="button"
          title="Upload dataset"
          className={BUTTON}
          onClick={() => {
            setGone(null);
            wizard.resume(ready);
            setOpener("wizard");
            setDialog("wizard");
          }}
        >
          <Upload aria-hidden className="size-4 shrink-0" />
          <span className="max-xl:sr-only">Upload dataset</span>
        </button>
        {active && !active.readonly && (
          <button
            ref={deleteButton}
            type="button"
            title="Delete workspace"
            className={BUTTON}
            onClick={() => {
              setDoomed({ id: active.id, name: active.name, fromWizard: false });
              setOpener("delete");
              setDialog("delete");
            }}
          >
            <Trash2 aria-hidden className="size-4 shrink-0" />
            <span className="max-xl:sr-only">Delete workspace</span>
          </button>
        )}
      </div>
      <p role="status" className="text-xs wrap-anywhere not-empty:mt-2 max-xl:sr-only">
        {message}
      </p>

      {dialog === "wizard" && (
        <UploadWizard
          wizard={wizard}
          workspaces={query}
          onClose={() => {
            wizard.leave();
            setDialog(null);
          }}
          onOpenWorkspace={(id) => {
            show(id);
            wizard.restart();
            setDialog(null);
          }}
          onDeleteWorkspace={(id, name) => {
            setDoomed({ id, name, fromWizard: true });
            setDialog("delete");
          }}
          onCloseAutoFocus={returnFocus}
        />
      )}
      {dialog === "delete" && doomed && (
        <DeleteWorkspace
          id={doomed.id}
          name={doomed.name}
          onCancel={() => {
            setDialog(doomed.fromWizard ? "wizard" : null);
          }}
          onDone={() => {
            if (doomed.id === currentId) show(undefined, true);
            setGone(doomed);
            if (doomed.id === job?.workspaceId) wizard.restart();
            setDialog(null);
          }}
          onCloseAutoFocus={returnFocus}
        />
      )}
    </div>
  );
}
