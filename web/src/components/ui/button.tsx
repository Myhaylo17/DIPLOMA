import { cva, type VariantProps } from "class-variance-authority";
import type { ComponentProps } from "react";
import { cn } from "@/lib/utils";

/** The look of a button, also for a link that stands among buttons. */
export const buttonVariants = cva(
  "inline-flex items-center justify-center gap-1.5 rounded text-sm font-medium whitespace-nowrap transition-colors disabled:pointer-events-none disabled:opacity-50",
  {
    variants: {
      variant: {
        default: "bg-accent text-white hover:bg-accent-hover",
        outline: "border border-line-strong/60 bg-surface text-ink hover:bg-accent-tint",
        danger: "bg-negative text-white hover:bg-negative-hover",
        ghost: "text-ink-muted hover:bg-accent-tint hover:text-ink",
      },
      size: { default: "h-9 px-3.5", sm: "h-8 px-2.5", icon: "size-8" },
    },
    defaultVariants: { variant: "outline", size: "sm" },
  },
);

export type ButtonProps = ComponentProps<"button"> & VariantProps<typeof buttonVariants>;

export function Button({ className, variant, size, type = "button", ...props }: ButtonProps) {
  return (
    <button type={type} className={cn(buttonVariants({ variant, size }), className)} {...props} />
  );
}
