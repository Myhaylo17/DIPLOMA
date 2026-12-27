import { createContext, type ReactNode, use } from "react";
import { createPortal } from "react-dom";

/** The place at the right of the page heading; `null` until the header is drawn. */
export const PageActionsSlot = createContext<HTMLElement | null>(null);

/**
 * Puts the main action of a page next to its heading. The page decides when there is one, so the
 * shell knows nothing about reports, and an action never needs a line of its own.
 */
export function PageActions({ children }: { children: ReactNode }) {
  const slot = use(PageActionsSlot);
  return slot && createPortal(children, slot);
}
