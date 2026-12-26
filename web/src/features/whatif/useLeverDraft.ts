import { useCallback, useEffect, useState } from "react";
import { useApp } from "@/state/appContext";
import { encodeLevers, type Levers, parseLevers } from "@/state/urlState";

export const DEBOUNCE_MS = 200;

export function setLever(levers: Levers, lever: string, key: string, value: number): Levers {
  return { ...levers, [lever]: { ...levers[lever], [key]: value } };
}

/**
 * Lever values while a slider moves. The draft is local, so the slider never lags; 200 ms after the
 * last move it goes into the link, and the link drives the request (KB §6.4).
 */
export function useLeverDraft() {
  const { url } = useApp();
  const { patch } = url;
  const applied = url.get("levers");
  const [draft, setDraft] = useState<Levers>(() => parseLevers(applied));
  const [seen, setSeen] = useState(applied);
  /** What this hook wrote last. The router applies it a render later, so it is not `seen` yet. */
  const [sent, setSent] = useState(applied);

  if (applied !== seen) {
    setSeen(applied);
    if (applied !== sent) {
      // The link changed from outside: the back button, a saved scenario, a reset.
      setSent(applied);
      setDraft(parseLevers(applied));
    }
  }

  const text = encodeLevers(draft);
  useEffect(() => {
    if (text === sent) return;
    const timer = setTimeout(() => {
      setSent(text);
      patch({ levers: text }, { replace: true });
    }, DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
    };
  }, [text, sent, patch]);

  const move = useCallback((lever: string, key: string, value: number) => {
    setDraft((current) => setLever(current, lever, key, value));
  }, []);
  const reset = useCallback(() => {
    setDraft({});
  }, []);

  /** Replaces all values at once, as if every slider had been moved there. */
  const set = useCallback((levers: Levers) => {
    setDraft(levers);
  }, []);

  return { draft, applied, move, reset, set, pending: text !== applied };
}
