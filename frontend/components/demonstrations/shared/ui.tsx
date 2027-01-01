'use client'

/**
 * Optimization — the few feature-specific pieces the screens share.
 * Everything else renders DS components from `@/components/ui` directly.
 */

import { HelpCircle } from '@/components/ui/solar-icons'

import { cn } from '@/lib/utils'
import { Button, ToggleGroup, ToggleGroupItem, Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui'

/* ── SegControl — single-select DS ToggleGroup ───────────────────────────
 * `stretch` makes it full-width; labels center inside each segment so they never wrap.
 * `size="sm"` is the h-9 control height (md is h-10). */

export function SegControl<T extends string>({
  value,
  onChange,
  options,
  className,
  stretch = false,
  size = 'md',
  ariaLabel,
}: {
  value: T
  onChange: (v: T) => void
  options: { id: T; label: string }[]
  className?: string
  /** full-width */
  stretch?: boolean
  size?: 'sm' | 'md'
  ariaLabel?: string
}) {
  return (
    <ToggleGroup
      type="single"
      size={size}
      value={value}
      onValueChange={(v) => {
        if (v) onChange(v as T)
      }}
      aria-label={ariaLabel}
      className={cn(stretch ? 'flex w-full' : 'inline-flex', className)}
    >
      {options.map((o) => (
        <ToggleGroupItem key={o.id} value={o.id} className={cn('whitespace-nowrap', stretch && 'flex-1')}>
          {o.label}
        </ToggleGroupItem>
      ))}
    </ToggleGroup>
  )
}

/* ── InlineHelp — help icon with a tooltip ─────────────────────────────── */

export function InlineHelp({ text }: { text: string }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button variant="bare" size="bare" aria-label={text} className="cursor-help rounded-md text-(--text-muted) hover:text-(--text-soft)">
          <HelpCircle aria-hidden className="size-3.5" />
        </Button>
      </TooltipTrigger>
      <TooltipContent className="max-w-64">{text}</TooltipContent>
    </Tooltip>
  )
}
