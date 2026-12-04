'use client'

import * as React from 'react'
import { forwardRef, type HTMLAttributes, type ReactNode } from 'react'
import { cn } from '@/lib/utils'
import { Text } from './text'

export type ProgressVariant = 'default' | 'brand' | 'success' | 'warning' | 'danger' | 'info' | 'segmented'
export type ProgressSize = 'sm' | 'md' | 'lg'

export interface ProgressProps extends HTMLAttributes<HTMLDivElement> {
  /** Current value (0 – max). If undefined or indeterminate=true, renders indeterminate state. */
  value?: number
  /** Maximum value. Defaults to 100. */
  max?: number
  /** Accessible label shown above the bar. */
  label?: ReactNode
  /** Explicitly show/hide numeric percentage text. Defaults to true when label is provided. */
  showValue?: boolean
  /** Visual color / style variant */
  variant?: ProgressVariant
  /** Height size: sm (h-1.5), md (h-2), lg (h-2.5) */
  size?: ProgressSize
  /** Number of segments when variant="segmented" or segments is provided. Defaults to 5. */
  segments?: number
  /** Indeterminate state */
  indeterminate?: boolean
}

const trackColors: Record<Exclude<ProgressVariant, 'segmented'>, string> = {
  default: 'bg-(--interactive-primary-bg)',
  brand: 'bg-(--interactive-primary-bg)',
  success: 'bg-(--success-solid)',
  warning: 'bg-(--warning-solid)',
  danger: 'bg-(--danger-solid)',
  info: 'bg-(--info-solid)',
}

const sizeClasses: Record<ProgressSize, string> = {
  sm: 'h-1.5',
  md: 'h-2',
  lg: 'h-2.5',
}

const Progress = forwardRef<HTMLDivElement, ProgressProps>(
  (
    {
      value,
      max = 100,
      label,
      showValue,
      variant = 'default',
      size = 'md',
      segments = 5,
      indeterminate = false,
      className,
      ...props
    },
    ref,
  ) => {
    const isIndeterminate = indeterminate || value === undefined
    const clamped = value !== undefined ? Math.min(Math.max(value, 0), max) : 0
    const percent = max > 0 ? (clamped / max) * 100 : 0
    const percentRounded = Math.round(percent)
    const isSegmented = variant === 'segmented'

    const fillColor = variant === 'segmented' ? trackColors.brand : trackColors[variant]

    return (
      <div
        ref={ref}
        data-slot="progress"
        className={cn('flex w-full flex-col gap-1.5', className)}
        {...props}
      >
        {/* Optional header row with label & numeric percentage */}
        {(label || showValue) && (
          <div className="flex items-center justify-between text-xs">
            {label && <Text as="span" className="font-medium text-(--text-default)">{label}</Text>}
            {(showValue ?? Boolean(label)) && !isIndeterminate && (
              <Text as="span" mono className="text-numeric text-(--text-muted)">
                {percentRounded}%
              </Text>
            )}
          </div>
        )}

        {/* Segmented bar */}
        {isSegmented ? (
          <div
            role="progressbar"
            aria-valuenow={clamped}
            aria-valuemin={0}
            aria-valuemax={max}
            aria-label={typeof label === 'string' ? label : `Progress: ${percentRounded}%`}
            className={cn('flex w-full items-center gap-1', sizeClasses[size])}
          >
            {Array.from({ length: segments }).map((_, index) => {
              const segmentThreshold = ((index + 1) / segments) * 100
              const isFilled = percent >= segmentThreshold
              const isPartial = percent > ((index) / segments) * 100 && percent < segmentThreshold
              const partialWidth = isPartial
                ? `${Math.max(0, Math.min(100, ((percent - (index / segments) * 100) / (100 / segments)) * 100))}%`
                : isFilled
                  ? '100%'
                  : '0%'

              return (
                <div
                  key={index}
                  className="relative h-full flex-1 overflow-hidden rounded-full bg-(--surface-subtle) border border-(--border-subtle)"
                >
                  <div
                    className={cn('h-full transition-[width,background-color] duration-300 ease-out', fillColor)}
                    style={{ width: partialWidth }}
                  />
                </div>
              )
            })}
          </div>
        ) : (
          /* Continuous bar */
          <div
            role="progressbar"
            aria-valuenow={isIndeterminate ? undefined : clamped}
            aria-valuemin={0}
            aria-valuemax={max}
            aria-label={typeof label === 'string' ? label : `Progress: ${percentRounded}%`}
            className={cn(
              'relative w-full overflow-hidden rounded-full border border-(--border-subtle) bg-(--surface-subtle)',
              sizeClasses[size],
            )}
          >
            {isIndeterminate ? (
              <div
                className={cn(
                  'h-full w-1/3 rounded-full motion-safe:animate-pulse transition-[transform,opacity] duration-500 ease-in-out',
                  fillColor,
                )}
                style={{
                  animation: 'shimmer 1.5s infinite ease-in-out',
                }}
              />
            ) : (
              <div
                className={cn(
                  'h-full rounded-full transition-[width,background-color] duration-300 ease-out',
                  fillColor,
                )}
                style={{ width: `${percent}%` }}
              />
            )}
          </div>
        )}
      </div>
    )
  },
)

Progress.displayName = 'Progress'
export { Progress }
