import { cn } from "@/lib/utils";

/**
 * The box of every filter: one height, border and focus ring, so that a list, a set of checkboxes
 * and a period picker look like members of one family.
 */
export const controlTrigger = (active: boolean): string =>
  cn(
    "inline-flex min-h-8 max-w-full items-center gap-2 rounded border bg-surface px-2.5 text-sm hover:bg-accent-tint data-[state=open]:border-accent data-[state=open]:bg-accent-tint",
    active ? "border-accent" : "border-line-strong/60",
  );
