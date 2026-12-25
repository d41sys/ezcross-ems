'use client'

/**
 * Optimization — the few feature-specific pieces the screens share.
 * Everything else renders DS components from `@/components/ui` directly.
 */

import { HelpCircle } from '@/components/ui/solar-icons'

import { cn } from '@/lib/utils'
import { Button, Text, ToggleGroup, ToggleGroupItem, Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui'

/* ── WaterfallRow — plain and offset modes (spec §8.6 note) ───────────── */

export function WaterfallRow({
  label,
  value,
  l,
  w,
  c,
  tc,
  offset,
}: {
  label: string
  value: string
  /** left offset — required in offset mode, ignored in plain mode */
  l?: string
  w: string
  /** bar colour (token `var(--…)`) */
  c: string
  /** value colour (token `var(--…)`) */
  tc: string
  offset?: boolean
}) {
  return (
    // On a phone the label takes the first line, so the bar and its value have room under it.
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
      <Text size="sm" tone="soft" truncate className="w-full shrink-0 sm:w-52">
        {label}
      </Text>
      <div aria-hidden className="relative h-5 min-w-0 flex-1 rounded-xs bg-(--surface-subtle)">
        <div className="absolute inset-y-0 rounded-xs" style={{ left: offset ? l : 0, width: w, background: c }} />
      </div>
      <Text mono size="sm" weight="semibold" align="right" className="w-20 shrink-0 whitespace-nowrap" style={{ color: tc }}>
        {value}
      </Text>
    </div>
  )
}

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
