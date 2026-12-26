import * as React from "react"
import { Slot } from "@radix-ui/react-slot"
import { cva, type VariantProps } from "class-variance-authority"

import { cn } from "@/lib/utils"

/* Button variants are backed by the DigiRES semantic token layer in globals.css.
 * Keep state styling in this primitive so feature screens can choose between
 * primary actions and quiet navigation/selection controls without overrides.
 * A button sinks a little while pressed. One that expands content in place stays still, and so do
 * `link` and `bare`; a list row built from another variant opts out with `active:scale-100`. */
const buttonVariants = cva(
  "motion-button inline-flex items-center justify-center gap-2 whitespace-nowrap text-sm font-medium no-underline transition-[background-color,border-color,color,scale] duration-150 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none active:scale-[0.96] motion-reduce:active:scale-100 [&[aria-expanded]:not([aria-haspopup])]:active:scale-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background disabled:pointer-events-none disabled:opacity-60 disabled:cursor-not-allowed [&_svg]:pointer-events-none [&_svg]:size-4 [&_svg]:shrink-0 [&_[data-slot=link-label]]:bg-none [&_[data-slot=link-label]]:pb-0 [&_[data-slot=link-label]]:after:hidden",
  {
    variants: {
      variant: {
        default:
          "bg-(--interactive-primary-bg) text-(--interactive-primary-text) hover:bg-(--interactive-primary-hover)",
        destructive:
          "bg-(--danger-solid) text-(--interactive-primary-text) hover:brightness-110",
        outline:
          "border border-(--border-default) bg-transparent text-(--text-default) hover:bg-(--interactive-ghost-hover)",
        secondary:
          "bg-(--interactive-secondary-bg) text-(--interactive-secondary-text) hover:bg-(--interactive-secondary-hover)",
        ghost:
          "text-(--text-soft) hover:text-(--text-default) hover:bg-(--interactive-ghost-hover)",
        link: "text-(--accent-on-background-weak) underline-offset-4 hover:underline active:scale-100",
        // No surface: for rows, tiles and swatches that style themselves (treemap tile, calendar day, list row).
        bare: "active:scale-100",
      },
      size: {
        // 28px, the control height of DESIGN.md; only lg is taller.
        default: "h-7 px-2.5 rounded-md",
        sm: "h-7 gap-1.5 px-2.5 rounded-md text-xs [&_svg]:size-3.5",
        lg: "h-11 px-8 rounded-md text-base",
        icon: "size-7 rounded-md",
        "icon-sm": "size-7 rounded-md",
        // No box metrics; the caller sizes the element.
        bare: "",
      },
      shape: {
        pill: "rounded-full",
        rounded: "rounded-md",
        square: "rounded-none",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  }
)

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {
  asChild?: boolean
  loading?: boolean
}

const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  (
    {
      className,
      variant,
      size,
      shape,
      asChild = false,
      loading = false,
      disabled,
      children,
      ...props
    },
    ref,
  ) => {
    const Comp = asChild ? Slot : "button"
    const isDisabled = disabled || loading

    return (
      <Comp
        data-slot="button"
        aria-busy={loading || undefined}
        disabled={isDisabled}
        className={cn(buttonVariants({ variant, size, shape, className }))}
        ref={ref}
        {...props}
      >
        {asChild ? (
          children
        ) : (
          <>
            {loading && (
              <svg
                className="animate-spin motion-reduce:animate-none size-4 shrink-0 text-current"
                xmlns="http://www.w3.org/2000/svg"
                fill="none"
                viewBox="0 0 24 24"
                aria-hidden="true"
              >
                <circle
                  className="opacity-25"
                  cx="12"
                  cy="12"
                  r="10"
                  stroke="currentColor"
                  strokeWidth="4"
                />
                <path
                  className="opacity-75"
                  fill="currentColor"
                  d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"
                />
              </svg>
            )}
            {children}
          </>
        )}
      </Comp>
    )
  },
)
Button.displayName = "Button"

export { Button, buttonVariants }
