import { TriangleAlert } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

interface ExtrapolatedProps {
  children: ReactNode;
  className?: string;
  /** Reads it out when it appears; not where something else already announces the answer. */
  announce?: boolean;
}

/** The hatched strip of everything that lies outside the changes the model was fitted on. */
export function Extrapolated({ children, className, announce = false }: ExtrapolatedProps) {
  return (
    <section
      {...(announce ? { role: "status" } : {})}
      className={cn(
        "relative overflow-hidden rounded-card border border-warning/40 bg-warning-tint py-3 pr-4 pl-7",
        className,
      )}
    >
      <span aria-hidden className="extrapolated absolute inset-y-0 left-0 w-3 opacity-70" />
      <p className="flex items-center gap-2 font-medium text-warning">
        <TriangleAlert aria-hidden className="size-4 shrink-0" /> Extrapolation: outside the changes
        the model has seen
      </p>
      {children}
    </section>
  );
}
