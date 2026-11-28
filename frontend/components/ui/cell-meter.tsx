'use client'

import * as React from 'react'
import { cn } from '@/lib/utils'
import { Text } from './text'
import { CHART_GROW_TRANSITION, chartStagger, useGrowIn } from './internal/use-chart-motion'

export type CellMeterTone = 'brand' | 'warning' | 'danger' | 'neutral'

export interface CellMeterProps extends React.HTMLAttributes<HTMLElement> {
  /** Number of segments (default 10) */
  totalCells?: number
  /** Filled segments; computed from `value`/`min`/`max` when omitted */
  filledCells?: number
  value?: number
  min?: number
  max?: number
  /** Eyebrow label */
  caption?: string
  /** Line under the caption */
  description?: string
  /** Formatted value shown right of the caption (defaults to `value`) */
  valueLabel?: string
  /** Axis labels under the meter; shown only when provided */
  minLabel?: string
  midLabel?: string
  maxLabel?: string
  /** Fill colour of the filled cells */
  tone?: CellMeterTone
  size?: 'sm' | 'md'
  className?: string
}

const TONE_FILL: Record<CellMeterTone, string> = {
  brand: 'bg-(--interactive-primary-bg)',
  warning: 'bg-(--warning-solid)',
  danger: 'bg-(--danger-solid)',
  neutral: 'bg-(--text-muted)',
}

const CELL_HEIGHT = { sm: 'h-2', md: 'h-3.5' } as const

export const CellMeter = React.forwardRef<HTMLElement, CellMeterProps>(
  (
    {
      totalCells = 10,
      filledCells,
      value,
      min = 0,
      max = 100,
      caption,
      description,
      valueLabel,
      minLabel,
      midLabel,
      maxLabel,
      tone = 'brand',
      size = 'md',
      className,
      ...props
    },
    ref,
  ) => {
    const grown = useGrowIn()
    const filled =
      typeof filledCells === 'number'
        ? Math.max(0, Math.min(totalCells, Math.round(filledCells)))
        : typeof value === 'number'
          ? Math.round(Math.max(0, Math.min(1, (value - min) / (max - min || 1))) * totalCells)
          : 0
    const displayValue = valueLabel ?? (typeof value === 'number' ? String(value) : undefined)
    const showAxis = Boolean(minLabel || midLabel || maxLabel)

    return (
      <figure
        ref={ref}
        data-slot="cell-meter"
        className={cn('flex w-full min-w-0 flex-col', size === 'sm' ? 'gap-1.5' : 'gap-2', className)}
        {...props}
      >
        {(caption || description || valueLabel) && (
          <figcaption className="flex min-w-0 items-baseline justify-between gap-3">
            <span className="flex min-w-0 flex-col gap-0.5">
              {caption && (
                <Text as="span" variant="eyebrow" truncate title={caption} className="truncate">
                  {caption}
                </Text>
              )}
              {description && <Text as="span" variant="small">{description}</Text>}
            </span>
            {displayValue && (
              <Text as="span" mono size={size === 'sm' ? 'xs' : 'sm'} tone="default" className="shrink-0">
                {displayValue}
              </Text>
            )}
          </figcaption>
        )}

        <div
          role="meter"
          aria-valuenow={value ?? filled}
          aria-valuemin={typeof value === 'number' ? min : 0}
          aria-valuemax={typeof value === 'number' ? max : totalCells}
          aria-valuetext={displayValue}
          aria-label={caption ?? 'Cell meter'}
          className="flex w-full items-center gap-0.5"
        >
          {Array.from({ length: totalCells }, (_, index) => {
            const isFilled = index < filled
            return (
              <span
                key={index}
                className={cn(
                  'min-w-0 flex-1 transition-[background-color,transform] origin-bottom',
                  CHART_GROW_TRANSITION,
                  CELL_HEIGHT[size],
                  isFilled && grown ? TONE_FILL[tone] : 'bg-(--border-subtle)',
                  isFilled && !grown && 'scale-y-50',
                )}
                style={chartStagger(index)}
              />
            )
          })}
        </div>

        {showAxis && (
          <div
            aria-hidden="true"
            className="flex items-center justify-between text-eyebrow-sm text-numeric text-(--text-muted)"
          >
            <Text as="span" mono className="text-eyebrow-sm leading-none">{minLabel}</Text>
            {midLabel && <Text as="span" mono className="text-eyebrow-sm leading-none">{midLabel}</Text>}
            <Text as="span" mono className="text-eyebrow-sm leading-none">{maxLabel}</Text>
          </div>
        )}
      </figure>
    )
  },
)

CellMeter.displayName = 'CellMeter'
