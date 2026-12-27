import { useSyncExternalStore } from "react";

/** How long an empty highlight waits: the pointer crosses the gap between two nodes in less. */
const REST_MS = 80;

/**
 * The factor under the pointer, shared by the tree and the waterfall.
 *
 * It lives outside React state on purpose. As state of the page every hover rebuilt all nodes of
 * the tree; React Flow then measured them again and hid the whole tree for a frame, which was seen
 * as flicker. Here a component subscribes to what it draws and nothing else is drawn again.
 */
export interface HighlightStore {
  get: () => string | null;
  set: (factor: string | null) => void;
  subscribe: (listener: () => void) => () => void;
}

export function createHighlight(rest = REST_MS): HighlightStore {
  let current: string | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const listeners = new Set<() => void>();
  const apply = (factor: string | null) => {
    if (factor === current) return;
    current = factor;
    for (const listener of listeners) listener();
  };
  return {
    get: () => current,
    set: (factor) => {
      clearTimeout(timer);
      if (factor === null) {
        timer = setTimeout(() => {
          apply(null);
        }, rest);
      } else apply(factor);
    },
    subscribe: (listener) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
  };
}

/** Draws the caller again only when what it selects from the highlight changes. */
export function useHighlight<T extends string | number | null>(
  store: HighlightStore,
  select: (factor: string | null) => T,
): T {
  return useSyncExternalStore(store.subscribe, () => select(store.get()));
}
