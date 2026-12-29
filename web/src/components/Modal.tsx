import { X } from "lucide-react";
import { Dialog } from "radix-ui";
import { type ReactNode, useId } from "react";
import { cn } from "@/lib/utils";
import { Button } from "./ui/button";

interface ModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  /** One line under the title; read together with it. */
  hint?: ReactNode;
  /** A question that a click beside the window must not answer. */
  alert?: boolean;
  /** `wide` is for work with several steps or a table, `tall` for a form with many fields. */
  size?: "default" | "tall" | "wide";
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
  size = "default",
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
          className={cn(
            "fixed left-1/2 z-50 -translate-x-1/2 overflow-y-auto rounded-card border border-line bg-surface p-5 shadow-xl",
            {
              default: "top-1/4 max-h-[70vh] w-[min(26rem,calc(100vw-2rem))]",
              tall: "top-[8dvh] max-h-[88dvh] w-[min(26rem,calc(100vw-2rem))]",
              wide: "top-[5dvh] scroll-pb-24 max-h-[90dvh] w-[min(56rem,calc(100vw-2rem))] max-sm:w-[calc(100vw-1rem)] max-sm:p-4",
            }[size],
          )}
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
