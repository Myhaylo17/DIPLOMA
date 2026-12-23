import { ChevronDown } from "lucide-react";
import { Popover as Radix } from "radix-ui";
import type { ReactNode } from "react";
import { controlTrigger } from "./control";

interface FilterPopoverProps {
  label: string;
  value: string;
  active?: boolean;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  children: ReactNode;
}

/** A filter shown as `Label  value ▾` that opens its editor below. */
export function FilterPopover({
  label,
  value,
  active,
  children,
  open,
  onOpenChange,
}: FilterPopoverProps) {
  return (
    <Radix.Root
      {...(open === undefined ? {} : { open })}
      {...(onOpenChange ? { onOpenChange } : {})}
    >
      <Radix.Trigger className={controlTrigger(active ?? false)}>
        <span className="text-ink-muted">{label}</span> <span className="font-medium">{value}</span>
        <ChevronDown aria-hidden className="size-3.5 text-ink-muted" />
      </Radix.Trigger>
      <Radix.Portal>
        <Radix.Content
          align="start"
          sideOffset={6}
          aria-label={label}
          className="z-40 max-h-[70vh] overflow-y-auto rounded-md border border-line bg-surface p-3 shadow-lg outline-none"
        >
          {children}
        </Radix.Content>
      </Radix.Portal>
    </Radix.Root>
  );
}
