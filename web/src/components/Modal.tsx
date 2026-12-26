import { X } from "lucide-react";
import { Dialog } from "radix-ui";
import { type ReactNode, useId } from "react";
import { Button } from "./ui/button";

interface ModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  /** One line under the title; read together with it. */
  hint?: ReactNode;
  /** A question that a click beside the window must not answer. */
  alert?: boolean;
  /** Where the focus goes; without it Radix returns it to `trigger`. */
  onCloseAutoFocus?: (event: Event) => void;
  /** The control that opens the window, when the window belongs to exactly one. */
  trigger?: ReactNode;
  children: ReactNode;
}

/** The one window of the application: focus stays inside, Escape closes it. */
export function Modal({
  open,
  onOpenChange,
  title,
  hint,
  alert = false,
  onCloseAutoFocus,
  trigger,
  children,
}: ModalProps) {
  const id = useId();
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      {trigger && <Dialog.Trigger asChild>{trigger}</Dialog.Trigger>}
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-ink/40" />
        <Dialog.Content
          {...(alert ? { role: "alertdialog" } : {})}
          aria-describedby={hint ? id : undefined}
          onInteractOutside={(event) => {
            if (alert) event.preventDefault();
          }}
          {...(onCloseAutoFocus ? { onCloseAutoFocus } : {})}
          className="fixed top-1/4 left-1/2 z-50 max-h-[70vh] w-[min(26rem,calc(100vw-2rem))] -translate-x-1/2 overflow-y-auto rounded-card border border-line bg-surface p-5 shadow-xl"
        >
          <div className="flex items-start justify-between gap-2">
            <Dialog.Title className="font-display text-base font-semibold">{title}</Dialog.Title>
            <Dialog.Close asChild>
              <Button variant="ghost" size="icon" aria-label="Close">
                <X aria-hidden className="size-4" />
              </Button>
            </Dialog.Close>
          </div>
          {hint && (
            <div id={id} className="mt-1 text-xs text-ink-muted">
              {hint}
            </div>
          )}
          {children}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
