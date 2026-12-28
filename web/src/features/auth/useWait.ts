import { useEffect, useState } from "react";

/** Seconds that are left of a wait, counted by the clock: a tab that slept does not fall behind. */
export function useWait(seconds: number) {
  const from = (length: number) => {
    const now = Date.now();
    return { until: now + length * 1000, now };
  };
  const [wait, setWait] = useState(() => from(seconds));
  const left = Math.max(0, Math.ceil((wait.until - wait.now) / 1000));
  useEffect(() => {
    if (left === 0) return;
    const timer = setTimeout(() => {
      setWait((old) => ({ ...old, now: Date.now() }));
    }, 1000);
    return () => {
      clearTimeout(timer);
    };
  }, [wait, left]);
  return {
    left,
    start: (length: number) => {
      setWait(from(length));
    },
  };
}

/** `45 s`, or `12 min` when it takes longer than a minute. */
export const waitText = (seconds: number): string =>
  seconds <= 60 ? `${seconds} s` : `${Math.ceil(seconds / 60)} min`;
