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
  /**
   * `nav` is for the dark sidebar: full width, the label stands above the control. `field` is for a
   * form: full width, the label stands beside or above it, and it can be marked as wrong.
   */
  variant?: "bar" | "nav" | "field";
  /** Stands for the value where the sidebar is a narrow rail. */
  icon?: LucideIcon;
  id?: string;
  required?: boolean;
  invalid?: boolean;
  /** Ids of the texts that explain the field or say what is wrong with it. */
  describedBy?: string | undefined;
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
  id,
  required,
  invalid,
  describedBy,
}: SelectProps) {
  const nav = variant === "nav";
  const field = variant === "field";
  const current = options.find((o) => o.value === value);
  return (
    <Radix.Root
      value={MARK + value}
      {...(required ? { required } : {})}
      onValueChange={(next) => {
        onChange(next.slice(MARK.length));
      }}
    >
      <Radix.Trigger
        id={id}
        aria-invalid={invalid}
        aria-describedby={describedBy}
        title={nav ? `${label}: ${current?.label ?? value}` : undefined}
        aria-label={nav ? label : `${label}: ${current?.label ?? value}`}
        className={
          nav
            ? "flex h-9 w-full items-center justify-between gap-2 rounded border border-nav-muted/50 bg-nav-raised px-2.5 text-sm text-white hover:border-nav-muted focus-visible:outline-nav-active max-xl:justify-center max-xl:px-0"
            : cn(
                controlTrigger(false),
                field && "h-9 w-full justify-between aria-invalid:border-negative",
              )
        }
      >
        {variant === "bar" && <span className="text-ink-muted">{label}</span>}
        {Icon && <Icon aria-hidden className="size-4.5 shrink-0 xl:hidden" />}
        <span
          className={cn(
            "truncate",
            nav && "max-xl:sr-only",
            variant === "bar" && "max-w-56 font-medium",
          )}
        >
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
          collisionPadding={8}
          // Above a window, which may hold the control.
          className="z-50 max-w-[var(--radix-select-content-available-width)] max-h-[min(22rem,var(--radix-select-content-available-height))] min-w-[max(10rem,var(--radix-select-trigger-width))] overflow-hidden rounded-md border border-line bg-surface shadow-lg"
        >
          <Radix.Viewport className="p-1">
            {options.map((o) => (
              <Radix.Item
                key={o.value}
                value={MARK + o.value}
                // Radix names an option by its label alone; the hint is part of what is seen.
                {...(o.hint
                  ? { "aria-label": `${o.label} ${o.hint}`, "aria-labelledby": undefined }
                  : {})}
                className="flex h-8 cursor-pointer items-center gap-2 rounded pr-3 pl-2 text-sm whitespace-nowrap outline-none select-none data-[highlighted]:bg-accent-tint data-[state=checked]:font-medium"
              >
                <span className="flex size-4 shrink-0 items-center justify-center">
                  <Radix.ItemIndicator>
                    <Check aria-hidden className="size-4 text-accent" />
                  </Radix.ItemIndicator>
                </span>
                <span className="truncate">
                  <Radix.ItemText>{o.label}</Radix.ItemText>
                </span>
                {o.hint && (
                  <>
                    {" "}
                    <span className="ml-auto shrink-0 pl-4 text-xs font-normal text-ink-muted">
                      {o.hint}
                    </span>
                  </>
                )}
              </Radix.Item>
            ))}
          </Radix.Viewport>
        </Radix.Content>
      </Radix.Portal>
    </Radix.Root>
  );
}
