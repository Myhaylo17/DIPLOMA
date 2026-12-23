import { Check, ChevronDown, type LucideIcon } from "lucide-react";
import { Select as Radix } from "radix-ui";
import { cn } from "@/lib/utils";
import { controlTrigger } from "./control";

export interface SelectOption {
  value: string;
  label: string;
  /** Muted text after the label, such as the id behind a display name. */
  hint?: string | undefined;
}

interface SelectProps {
  label: string;
  value: string;
  options: SelectOption[];
  onChange: (value: string) => void;
  /** `nav` is for the dark sidebar: full width, the label stands above the control. */
  variant?: "bar" | "nav";
  /** Stands for the value where the sidebar is a narrow rail. */
  icon?: LucideIcon;
}

/** Radix keeps the empty value for "nothing chosen", while here it means "all": mark every value. */
const MARK = "=";

/**
 * The one drop-down of the application, shown as `Label  value ▾`: a listbox with arrow keys,
 * Home, End and typing to find an option.
 */
export function Select({
  label,
  value,
  options,
  onChange,
  variant = "bar",
  icon: Icon,
}: SelectProps) {
  const nav = variant === "nav";
  const current = options.find((o) => o.value === value);
  return (
    <Radix.Root
      value={MARK + value}
      onValueChange={(next) => {
        onChange(next.slice(MARK.length));
      }}
    >
      <Radix.Trigger
        title={nav ? `${label}: ${current?.label ?? value}` : undefined}
        aria-label={nav ? label : `${label}: ${current?.label ?? value}`}
        className={
          nav
            ? "flex h-9 w-full items-center justify-between gap-2 rounded border border-nav-muted/50 bg-nav-raised px-2.5 text-sm text-white hover:border-nav-muted focus-visible:outline-nav-active max-xl:justify-center max-xl:px-0"
            : controlTrigger(false)
        }
      >
        {!nav && <span className="text-ink-muted">{label}</span>}
        {Icon && <Icon aria-hidden className="size-4.5 shrink-0 xl:hidden" />}
        <span className={cn("truncate", nav ? "max-xl:sr-only" : "max-w-56 font-medium")}>
          <Radix.Value>{current?.label ?? value}</Radix.Value>
        </span>
        <Radix.Icon asChild>
          <ChevronDown
            aria-hidden
            className={cn(
              "size-3.5 shrink-0",
              nav ? "text-nav-muted max-xl:hidden" : "text-ink-muted",
            )}
          />
        </Radix.Icon>
      </Radix.Trigger>
      <Radix.Portal>
        <Radix.Content
          position="popper"
          align="start"
          sideOffset={6}
          className="z-40 max-h-[min(22rem,var(--radix-select-content-available-height))] min-w-[max(10rem,var(--radix-select-trigger-width))] overflow-hidden rounded-md border border-line bg-surface shadow-lg"
        >
          <Radix.Viewport className="p-1">
            {options.map((o) => (
              <Radix.Item
                key={o.value}
                value={MARK + o.value}
                className="flex h-8 cursor-pointer items-center gap-2 rounded pr-3 pl-2 text-sm whitespace-nowrap outline-none select-none data-[highlighted]:bg-accent-tint data-[state=checked]:font-medium"
              >
                <span className="flex size-4 shrink-0 items-center justify-center">
                  <Radix.ItemIndicator>
                    <Check aria-hidden className="size-4 text-accent" />
                  </Radix.ItemIndicator>
                </span>
                <Radix.ItemText>{o.label}</Radix.ItemText>
                {o.hint && (
                  <span className="ml-auto pl-4 text-xs font-normal text-ink-muted">{o.hint}</span>
                )}
              </Radix.Item>
            ))}
          </Radix.Viewport>
        </Radix.Content>
      </Radix.Portal>
    </Radix.Root>
  );
}
