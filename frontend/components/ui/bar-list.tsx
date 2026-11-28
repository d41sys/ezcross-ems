'use client'

import * as React from 'react'
import { cn } from '@/lib/utils'
import { Button } from './button'
import { Link } from './link'
import { Text } from './text'
import { SlidingHighlight } from './internal/sliding-highlight'
import { CHART_GROW_TRANSITION, chartStagger, useGrowIn } from './internal/use-chart-motion'

export interface BarListItem {
  /** Row label */
  name: string
  /** Numeric value */
  value: number
  /** Secondary label shown after the name */
  subtitle?: string
  /** Render this row in the brand colour */
  highlighted?: boolean
  /** Icon shown before the name */
  icon?: React.ReactNode
  /** Makes the row a link */
  href?: string
}

export interface BarListProps extends React.HTMLAttributes<HTMLElement> {
  data: BarListItem[]
  /** Formats the value column (default: up to 1 decimal) */
  valueFormatter?: (value: number) => string
  /** Scale maximum. Defaults to the largest value in `data` */
  max?: number
  /** Eyebrow title */
  caption?: string
  /** Line under the caption */
  description?: string
  className?: string
  /** Makes rows buttons */
  onItemClick?: (item: BarListItem, index: number) => void
  /**
   * `square` (default): hairline track under each label, square ends.
   * `rounded`: a soft rounded bar sits behind the label (Tremor-style), value outside on the right.
   */
  variant?: 'square' | 'rounded'
}

const numberFormat = new Intl.NumberFormat('en-US', { maximumFractionDigits: 1 })

export const BarList = React.forwardRef<HTMLElement, BarListProps>(
  (
    {
      data = [],
      valueFormatter = (value) => numberFormat.format(value),
      max: explicitMax,
      caption,
      description,
      className,
      onItemClick,
      variant = 'square',
      ...props
    },
    ref,
  ) => {
    const grown = useGrowIn()
    const scaleMax =
      explicitMax && explicitMax > 0
        ? explicitMax
        : Math.max(0, ...data.map((item) => item.value)) || 100

    return (
      <figure
        ref={ref}
        data-slot="bar-list"
        className={cn('flex w-full min-w-0 flex-col gap-3', className)}
        {...props}
      >
        {(caption || description) && (
          <figcaption className="flex min-w-0 flex-col gap-0.5">
            {caption && <Text as="span" variant="eyebrow">{caption}</Text>}
            {description && <Text as="span" variant="small">{description}</Text>}
          </figcaption>
        )}

        {data.length === 0 ? (
          <Text as="p" variant="caption" align="center" className="py-4">No data available</Text>
        ) : (
          <div className="relative isolate">
          {(onItemClick || data.some((item) => item.href)) && (
            <SlidingHighlight items="[data-slot=bar-list-row]" className="rounded-md bg-(--surface-hover)" />
          )}
          <ul className={cn('flex flex-col', variant === 'rounded' ? 'gap-1.5' : 'gap-1')}>
            {data.map((item, index) => {
              const pct = Math.min(100, Math.max(0, (item.value / scaleMax) * 100))
              const formatted = valueFormatter(item.value)
              const highlighted = item.highlighted ?? false
              const title = item.subtitle ? `${item.name} (${item.subtitle})` : item.name

              const label = (
                <span className="flex min-w-0 items-center gap-1.5" title={title}>
                  {item.icon && <span className="shrink-0 text-(--text-muted) [&_svg]:size-3.5">{item.icon}</span>}
                  <Text as="span" size="sm" tone="default" truncate className="truncate">{item.name}</Text>
                  {item.subtitle && <Text as="span" size="xs" tone="muted" truncate className="truncate">{item.subtitle}</Text>}
                </span>
              )

              const rounded = (
                <span className="flex min-w-0 items-center gap-3">
                  <span
                    role="progressbar"
                    aria-valuenow={item.value}
                    aria-valuemin={0}
                    aria-valuemax={scaleMax}
                    aria-label={`${item.name}: ${formatted}`}
                    className="relative flex h-8 min-w-0 flex-1 items-center"
                  >
                    <span
                      className={cn(
                        'absolute inset-y-0 left-0 rounded-md transition-[width]',
                        CHART_GROW_TRANSITION,
                        highlighted
                          ? 'bg-[color-mix(in_oklab,var(--interactive-primary-bg)_22%,transparent)]'
                          : 'bg-(--surface-subtle)',
                      )}
                      style={{ width: grown ? `max(${pct}%, 0.5rem)` : '0%', ...chartStagger(index) }}
                    />
                    <span className="relative min-w-0 px-2.5">{label}</span>
                  </span>
                  <Text
                    as="span"
                    mono
                    size="sm"
                    align="right"
                    tone={highlighted ? 'brand' : 'default'}
                    className="min-w-16 shrink-0"
                  >
                    {formatted}
                  </Text>
                </span>
              )

              const square = (
                <>
                  <span className="flex min-w-0 items-center justify-between gap-3">
                    {label}
                    <Text
                      as="span"
                      mono
                      size="sm"
                      align="right"
                      tone={highlighted ? 'brand' : 'default'}
                      className="shrink-0"
                    >
                      {formatted}
                    </Text>
                  </span>
                  <span
                    role="progressbar"
                    aria-valuenow={item.value}
                    aria-valuemin={0}
                    aria-valuemax={scaleMax}
                    aria-label={`${item.name}: ${formatted}`}
                    className="relative block h-1.5 w-full overflow-hidden bg-(--surface-subtle)"
                  >
                    <span
                      className={cn(
                        'absolute inset-y-0 left-0 origin-left transition-[width]',
                        CHART_GROW_TRANSITION,
                        highlighted ? 'bg-(--interactive-primary-bg)' : 'bg-(--border-strong)',
                      )}
                      style={{ width: grown ? `${pct}%` : '0%', ...chartStagger(index) }}
                    />
                  </span>
                </>
              )

              const row = variant === 'rounded' ? rounded : square
              const rowClass = cn('flex w-full min-w-0 flex-col', variant === 'rounded' ? 'py-0' : 'gap-1.5 py-1.5')
              const interactiveClass = cn(
                rowClass,
                '-mx-1.5 rounded-md px-1.5 text-left',
                'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring',
              )

              return (
                <li key={`${item.name}-${index}`} className="min-w-0">
                  {item.href ? (
                    <Button
                      asChild
                      variant="bare"
                      size="bare"
                      className={cn(
                        interactiveClass,
                        'active:scale-100 justify-start font-normal [&>span]:flex [&>span]:w-full [&>span]:flex-col [&>span]:bg-none',
                        variant === 'square' && '[&>span]:gap-1.5',
                      )}
                    >
                      <Link href={item.href} data-slot="bar-list-row" showExternalIcon={false} className="w-full">
                        {row}
                      </Link>
                    </Button>
                  ) : onItemClick ? (
                    <Button
                      type="button"
                      variant="bare"
                      size="bare"
                      data-slot="bar-list-row"
                      onClick={() => onItemClick(item, index)}
                      className={cn(interactiveClass, 'active:scale-100 justify-start font-normal')}
                    >
                      {row}
                    </Button>
                  ) : (
                    <div className={rowClass}>{row}</div>
                  )}
                </li>
              )
            })}
          </ul>
          </div>
        )}
      </figure>
    )
  },
)

BarList.displayName = 'BarList'
