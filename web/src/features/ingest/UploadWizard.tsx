/** Upload a file, map its columns, build a workspace: three steps in one window (ADR-0026). */
import type { UseQueryResult } from "@tanstack/react-query";
import type { WorkspaceList } from "@/api/types";
import { Modal } from "@/components/Modal";
import { QueryState } from "@/components/QueryState";
import { BuildStep } from "./BuildStep";
import { MapStep } from "./MapStep";
import { Stepper } from "./parts";
import { UploadStep } from "./UploadStep";
import type { Wizard } from "./useWizard";

interface UploadWizardProps {
  wizard: Wizard;
  /** Holds the limits of the server. */
  workspaces: UseQueryResult<WorkspaceList>;
  onClose: () => void;
  onOpenWorkspace: (id: string) => void;
  onDeleteWorkspace: (id: string, name: string) => void;
  onCloseAutoFocus: (event: Event) => void;
}

export function UploadWizard({
  wizard,
  workspaces,
  onClose,
  onOpenWorkspace,
  onDeleteWorkspace,
  onCloseAutoFocus,
}: UploadWizardProps) {
  const { step, draft, job, notice } = wizard;
  const restart = () => {
    wizard.restart();
  };
  return (
    <Modal
      open
      size="wide"
      title="Upload dataset"
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      onCloseAutoFocus={onCloseAutoFocus}
    >
      <Stepper step={step} />
      <div className="mt-5">
        {step === 2 && job ? (
          <BuildStep
            job={job}
            onOpen={() => {
              onOpenWorkspace(job.workspaceId);
            }}
            onDelete={() => {
              onDeleteWorkspace(job.workspaceId, job.name);
            }}
            onChangeMapping={wizard.changeMapping}
            onRestart={restart}
          />
        ) : step === 1 && draft ? (
          <MapStep
            draft={draft}
            onEdit={wizard.edit}
            onStarted={wizard.started}
            onExpired={wizard.restart}
            onBack={restart}
          />
        ) : (
          <QueryState query={workspaces} height={240}>
            {({ ingest }) => (
              <UploadStep limits={ingest} notice={notice} onAccepted={wizard.accept} />
            )}
          </QueryState>
        )}
      </div>
    </Modal>
  );
}
