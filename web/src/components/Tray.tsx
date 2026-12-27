import { type ReactNode, useId } from "react";
import { cn } from "@/lib/utils";

interface TrayProps {
  /** Heading of the group; a tray without one only holds its cards together. */
  title?: string;
  /** One line under the heading. */
  hint?: string;
  actions?: ReactNode;
  children: ReactNode;
  /** Layout of the cards; stacked by default. */
  className?: string;
}

/** A sunken tray that holds related cards as one group. */
export function Tray({ title, hint, actions, children, className }: TrayProps) {
  const id = useId();
  const Group = title ? "section" : "div";
  return (
    <Group
      {...(title ? { "aria-labelledby": id } : {})}
      className="min-w-0 rounded-tray border border-line/80 bg-sunken/70 p-1.5"
    >
      {title && (
        <header className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 px-2.5 pt-1.5 pb-2.5">
          <div className="min-w-0">
            <h2 id={id} className="font-display text-sm font-semibold">
              {title}
            </h2>
            {hint && <p className="text-xs text-ink-muted">{hint}</p>}
          </div>
          {actions}
        </header>
      )}
      <div className={cn("grid min-w-0 grid-cols-1 gap-1.5", className)}>{children}</div>
    </Group>
  );
}
