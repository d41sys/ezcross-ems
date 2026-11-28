"use client"

import * as React from "react"
import * as SeparatorPrimitive from "@radix-ui/react-separator"

import { cn } from "@/lib/utils"
import { Text } from "./text"

export type SeparatorVariant = "solid" | "strong" | "dashed" | "dotted" | "fade" | "double" | "dots"

export interface SeparatorProps extends React.ComponentPropsWithoutRef<typeof SeparatorPrimitive.Root> {
  /**
   * - `solid` hairline (default) · `strong` darker hairline
   * - `dashed` / `dotted` broken rule · `fade` hairline fading out at both ends
   * - `double` two hairlines · `dots` three centred dots (section break)
   */
  variant?: SeparatorVariant
  /** Text (or node) set into the rule, e.g. "or", a date, a section name. Horizontal only. */
  label?: React.ReactNode
  labelAlign?: "start" | "center" | "end"
}

const HORIZONTAL: Record<Exclude<SeparatorVariant, "dots">, string> = {
  solid: "h-px w-full bg-(--border-subtle)",
  strong: "h-px w-full bg-(--border-strong)",
  dashed: "h-0 w-full border-t border-dashed border-(--border-strong)",
  dotted: "h-0 w-full border-t-2 border-dotted border-(--border-strong)",
  fade: "h-px w-full bg-[linear-gradient(to_right,transparent,var(--border-strong),transparent)]",
  double: "h-[3px] w-full border-y border-(--border-default)",
}

const VERTICAL: Record<Exclude<SeparatorVariant, "dots">, string> = {
  solid: "h-full w-px bg-(--border-subtle)",
  strong: "h-full w-px bg-(--border-strong)",
  dashed: "h-full w-0 border-l border-dashed border-(--border-strong)",
  dotted: "h-full w-0 border-l-2 border-dotted border-(--border-strong)",
  fade: "h-full w-px bg-[linear-gradient(to_bottom,transparent,var(--border-strong),transparent)]",
  double: "h-full w-[3px] border-x border-(--border-default)",
}

const Separator = React.forwardRef<React.ElementRef<typeof SeparatorPrimitive.Root>, SeparatorProps>(
  (
    { className, orientation = "horizontal", decorative = true, variant = "solid", label, labelAlign = "center", ...props },
    ref
  ) => {
    const horizontal = orientation === "horizontal"

    if (variant === "dots") {
      return (
        <SeparatorPrimitive.Root
          ref={ref}
          decorative={decorative}
          orientation={orientation}
          data-variant="dots"
          className={cn(
            "flex shrink-0 items-center justify-center gap-1.5 text-(--text-muted)",
            horizontal ? "w-full py-1" : "h-full flex-col px-1",
            className
          )}
          {...props}
        >
          {[0, 1, 2].map((i) => (
            <span key={i} className="size-1 rounded-full bg-current opacity-60" />
          ))}
        </SeparatorPrimitive.Root>
      )
    }

    const line = horizontal ? HORIZONTAL[variant] : VERTICAL[variant]

    if (label && horizontal) {
      return (
        <SeparatorPrimitive.Root
          ref={ref}
          decorative={decorative}
          orientation={orientation}
          data-variant={variant}
          className={cn("flex w-full shrink-0 items-center gap-3", className)}
          {...props}
        >
          <span aria-hidden="true" className={cn(line, labelAlign === "start" ? "max-w-4" : "flex-1")} />
          <Text as="span" className="shrink-0 text-eyebrow-sm text-(--text-muted)">{label}</Text>
          <span aria-hidden="true" className={cn(line, labelAlign === "end" ? "max-w-4" : "flex-1")} />
        </SeparatorPrimitive.Root>
      )
    }

    return (
      <SeparatorPrimitive.Root
        ref={ref}
        decorative={decorative}
        orientation={orientation}
        data-variant={variant}
        className={cn("shrink-0", line, className)}
        {...props}
      />
    )
  }
)
Separator.displayName = SeparatorPrimitive.Root.displayName

export { Separator }
