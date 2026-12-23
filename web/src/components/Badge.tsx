import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

const TONES = {
  neutral: "border-line bg-sunken text-ink-muted",
  accent: "border-accent/30 bg-accent-tint text-accent",
  positive: "border-positive/30 bg-positive-tint text-positive",
  negative: "border-negative/30 bg-negative-tint text-negative",
  warning: "border-warning/30 bg-warning-tint text-warning",
  quarantine: "border-quarantine/30 bg-quarantine-tint text-quarantine",
} as const;

export type Tone = keyof typeof TONES;

export function Badge({
  tone = "neutral",
  children,
  className,
  title,
}: {
  tone?: Tone;
  children: ReactNode;
  className?: string;
  title?: string;
}) {
  return (
    <span
      title={title}
      className={cn(
        "inline-flex items-center gap-1 rounded-sm border px-1.5 py-0.5 text-xs font-medium whitespace-nowrap",
        TONES[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}
