import { createContext, useContext } from "react";

export type OpenExplain = (key: string) => void;

export const ExplainContext = createContext<OpenExplain | null>(null);

/** Opens the Explain drawer for a number; a no-op outside the provider (isolated tests). */
export function useExplain(): OpenExplain {
  return useContext(ExplainContext) ?? (() => undefined);
}
