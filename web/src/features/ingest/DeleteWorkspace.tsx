import { useRef } from "react";
import { useDeleteWorkspace } from "@/api/queries";
import { Modal } from "@/components/Modal";
import { Button } from "@/components/ui/button";

interface DeleteWorkspaceProps {
  id: string;
  name: string;
  onCancel: () => void;
  onDone: () => void;
  onCloseAutoFocus: (event: Event) => void;
}

/** Asks before a workspace is deleted for good. */
export function DeleteWorkspace({
  id,
  name,
  onCancel,
  onDone,
  onCloseAutoFocus,
}: DeleteWorkspaceProps) {
  const remove = useDeleteWorkspace();
  const running = useRef(false);
  const click = () => {
    if (running.current) return;
    running.current = true;
    remove.mutate(id, {
      onSuccess: onDone,
      onSettled: () => {
        running.current = false;
      },
    });
  };
  return (
    <Modal
      open
      alert
      title="Delete workspace?"
      hint={
        <span className="text-sm wrap-anywhere text-ink">
          “{name}” will be deleted together with its uploaded file and its saved scenarios. This
          cannot be undone.
        </span>
      }
      onOpenChange={(open) => {
        if (!open && !remove.isPending) onCancel();
      }}
      onCloseAutoFocus={onCloseAutoFocus}
    >
      <div className="mt-4 space-y-3">
        {remove.isError && (
          <p role="alert" className="text-sm text-negative">
            {remove.error.message}
          </p>
        )}
        <div className="flex justify-end gap-2">
          {/* The safe answer has the focus: a stray Enter deletes nothing. */}
          <Button autoFocus size="default" onClick={onCancel} disabled={remove.isPending}>
            Cancel
          </Button>
          <Button variant="danger" size="default" onClick={click} disabled={remove.isPending}>
            {remove.isPending ? "Deleting…" : "Delete workspace"}
          </Button>
        </div>
      </div>
    </Modal>
  );
}
