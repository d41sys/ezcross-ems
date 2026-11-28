'use client'

import * as React from 'react'
import { cn } from '@/lib/utils'
import { Text } from './text'
import {
  CHART_GROW_TRANSITION,
  chartStagger,
  useElementSize,
  useGrowIn,
} from './internal/use-chart-motion'

export interface TickRulerLabel {
  value: number
  label: string
}

export interface TickRulerMarker {
  value: number
  label?: string
  /** `brand` (default) for the primary marker, `neutral` for references */
  tone?: 'brand' | 'neutral'
}

export interface TickRulerProps extends React.HTMLAttributes<HTMLElement> {
  /** Tick marks along the ruler, both ends included (default 41) */
  ticks?: number
  /** Every n-th tick is a major tick with a label (default 5) */
  majorInterval?: number
  /** Scale [min, max] (default [0, 100]) */
  range?: [number, number]
  /** Shaded band [start, end] in scale values */
  highlightRange?: [number, number]
  /** Shorthand for a single brand marker */
  currentValue?: number
  markers?: TickRulerMarker[]
  /** Explicit axis labels; defaults to labels under the major ticks */
  labels?: TickRulerLabel[]
  /** Formats default tick labels */
  tickFormatter?: (value: number) => string
  caption?: string
  description?: string
  /** Summary value right of the caption */
  valueLabel?: string
  className?: string
}

/** Minimum px between minor ticks / major labels before density drops. */
const MIN_MINOR_SPACING = 5
const MIN_LABEL_SPACING = 44

export const TickRuler = React.forwardRef<HTMLElement, TickRulerProps>(
  (
    {
      ticks = 41,
      majorInterval = 5,
      range = [0, 100],
      highlightRange,
      currentValue,
      markers: explicitMarkers,
      labels,
      tickFormatter = (value) => String(Math.round(value * 100) / 100),
      caption,
      description,
      valueLabel,
      className,
      ...props
    },
    ref,
  ) => {
    const grown = useGrowIn()
    const [trackRef, { width }] = useElementSize<HTMLDivElement>()
    const [min, max] = range
    const span = max - min || 1
    const toPct = (value: number) => Math.min(100, Math.max(0, ((value - min) / span) * 100))

    const tickCount = Math.max(2, ticks)
    const minorSpacing = width > 0 ? width / (tickCount - 1) : Infinity
    const showMinor = minorSpacing >= MIN_MINOR_SPACING
    const majorSpacing = minorSpacing * majorInterval
    const labelEvery = Math.max(1, Math.ceil(MIN_LABEL_SPACING / majorSpacing))

    const tickMarks = Array.from({ length: tickCount }, (_, index) => {
      const isMajor = index % majorInterval === 0 || index === tickCount - 1
      return { index, isMajor, pct: (index / (tickCount - 1)) * 100 }
    }).filter((tick) => tick.isMajor || showMinor)

    const axisLabels: TickRulerLabel[] =
      labels ??
      tickMarks
        .filter((tick) => tick.isMajor)
        .filter((tick, i, majors) => i % labelEvery === 0 || i === majors.length - 1)
        .map((tick) => {
          const value = min + (tick.pct / 100) * span
          return { value, label: tickFormatter(value) }
        })

    const markers: TickRulerMarker[] = [
      ...(explicitMarkers ?? []),
      ...(typeof currentValue === 'number' ? [{ value: currentValue }] : []),
    ]

    return (
      <figure
        ref={ref}
        data-slot="tick-ruler"
        className={cn('flex w-full min-w-0 flex-col gap-2', className)}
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
            {valueLabel && <Text as="span" mono size="sm" tone="default" className="shrink-0">{valueLabel}</Text>}
          </figcaption>
        )}

        <div
          role="img"
          aria-label={
            caption ??
            `Scale ${min} to ${max}${markers.length ? `, marker at ${markers.map((m) => m.value).join(', ')}` : ''}`
          }
          className="flex flex-col gap-1.5"
        >
          {/* Marker labels row */}
          {markers.some((marker) => marker.label) && (
            <div className="relative h-4" aria-hidden="true">
              {markers.map((marker, index) =>
                marker.label ? (
                  <Text
                    as="span"
                    key={`${marker.value}-${index}`}
                    mono
                    truncate
                    tone={marker.tone === 'neutral' ? 'muted' : 'brand'}
                    className={cn(
                      'absolute top-0 max-w-[50%] -translate-x-1/2 whitespace-nowrap text-eyebrow-sm leading-none transition-[left]',
                      CHART_GROW_TRANSITION,
                    )}
                    style={{ left: `clamp(0%, ${grown ? toPct(marker.value) : 0}%, 100%)` }}
                    title={marker.label}
                  >
                    {marker.label}
                  </Text>
                ) : null,
              )}
            </div>
          )}

          {/* Ticks */}
          <div ref={trackRef} className="relative h-6 w-full border-b border-(--border-default)" aria-hidden="true">
            {highlightRange && (
              <span
                className={cn('absolute inset-y-0 bg-(--interactive-primary-bg)/12 transition-[width]', CHART_GROW_TRANSITION)}
                style={{
                  left: `${toPct(highlightRange[0])}%`,
                  width: grown ? `${toPct(highlightRange[1]) - toPct(highlightRange[0])}%` : '0%',
                }}
              />
            )}
            {tickMarks.map((tick, i) => (
              <span
                key={tick.index}
                className={cn(
                  'absolute bottom-0 w-px origin-bottom transition-transform',
                  CHART_GROW_TRANSITION,
                  tick.isMajor ? 'h-4 bg-(--text-muted)' : 'h-2 bg-(--border-strong)',
                  grown ? 'scale-y-100' : 'scale-y-0',
                )}
                style={{ left: `calc(${tick.pct}% - ${tick.pct / 100}px)`, ...chartStagger(Math.floor(i / 4)) }}
              />
            ))}
            {markers.map((marker, index) => (
              <span
                key={`${marker.value}-${index}`}
                className={cn(
                  'absolute -bottom-px top-0 w-0.5 -translate-x-1/2 transition-[left]',
                  CHART_GROW_TRANSITION,
                  marker.tone === 'neutral' ? 'bg-(--text-soft)' : 'bg-(--interactive-primary-bg)',
                )}
                style={{ left: `${grown ? toPct(marker.value) : 0}%` }}
              />
            ))}
          </div>

          {/* Axis labels */}
          <div className="relative h-4" aria-hidden="true">
            {axisLabels.map((label, index) => {
              const pct = toPct(label.value)
              return (
                <Text
                  as="span"
                  key={`${label.label}-${index}`}
                  mono
                  tone="muted"
                  className={cn(
                    'absolute top-0 whitespace-nowrap text-eyebrow-sm leading-none',
                    pct <= 0 ? 'translate-x-0' : pct >= 100 ? '-translate-x-full' : '-translate-x-1/2',
                  )}
                  style={{ left: `${pct}%` }}
                >
                  {label.label}
                </Text>
              )
            })}
          </div>
        </div>
      </figure>
    )
  },
)

TickRuler.displayName = 'TickRuler'
