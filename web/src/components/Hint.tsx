import { Tooltip } from "radix-ui";
import type { ReactElement, ReactNode } from "react";
import { cn } from "@/lib/utils";

/** The surface of every tooltip, on charts and on controls. */
export const TOOLTIP_SURFACE =
  "rounded-md border border-line bg-surface text-xs whitespace-normal text-ink shadow-lg";

interface HintProps {
  content: ReactNode;
  /** One focusable element: the hint opens on hover and on keyboard focus. */
  children: ReactElement;
  side?: "top" | "right" | "bottom" | "left";
  className?: string;
  /** For a trigger that does nothing else: a click must not close what the pointer opened. */
  info?: boolean;
}

/** A tooltip on a control. It must never hold the only copy of something the reader needs. */
export function Hint({ content, children, side = "top", className, info = false }: HintProps) {
  return (
    <Tooltip.Root>
      <Tooltip.Trigger
        asChild
        {...(info
          ? {
              onPointerDown: (event) => {
                event.preventDefault();
              },
              onClick: (event) => {
                event.preventDefault();
              },
            }
          : {})}
      >
        {children}
      </Tooltip.Trigger>
      <Tooltip.Portal>
        <Tooltip.Content
          side={side}
          sideOffset={6}
          collisionPadding={12}
          className={cn(TOOLTIP_SURFACE, "z-50 max-w-72 px-3 py-2", className)}
        >
          {content}
        </Tooltip.Content>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
}
