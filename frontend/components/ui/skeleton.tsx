'use client'

import * as React from 'react'
import { cn } from '@/lib/utils'

export type SkeletonAnimation = 'shimmer' | 'pulse' | 'none'

export interface SkeletonProps extends React.HTMLAttributes<HTMLDivElement> {
  /** Shape: `rectangular` (default), `circular`, `text` (one line of copy), `pill`. */
  variant?: 'rectangular' | 'circular' | 'text' | 'pill'
  /** `shimmer` sweeps a light band (default), `pulse` fades in and out, `none` is static. */
  animation?: SkeletonAnimation
  width?: number | string
  height?: number | string
}

const variantClasses: Record<NonNullable<SkeletonProps['variant']>, string> = {
  rectangular: 'rounded-md',
  circular: 'rounded-full',
  text: 'h-3.5 rounded-xs',
  pill: 'rounded-full',
}

const animationClasses: Record<SkeletonAnimation, string> = {
  shimmer:
    'bg-[linear-gradient(90deg,var(--surface-200)_25%,var(--surface-100)_50%,var(--surface-200)_75%)] bg-size-[200%_100%] motion-safe:animate-shimmer',
  pulse: 'bg-(--surface-200) motion-safe:animate-pulse',
  none: 'bg-(--surface-200)',
}

/** Placeholder block. Compose it, or use the presets below for common layouts. */
const Skeleton = React.forwardRef<HTMLDivElement, SkeletonProps>(
  ({ className, variant = 'rectangular', animation = 'shimmer', width, height, style, 'aria-hidden': ariaHidden, ...props }, ref) => (
    <div
      ref={ref}
      data-slot="skeleton"
      aria-hidden={ariaHidden ?? true}
      className={cn(animationClasses[animation], variantClasses[variant], className)}
      style={{
        width: typeof width === 'number' ? `${width}px` : width,
        height: typeof height === 'number' ? `${height}px` : height,
        ...style,
      }}
      {...props}
    />
  ),
)
Skeleton.displayName = 'Skeleton'

interface PresetProps {
  className?: string
  animation?: SkeletonAnimation
}

/** Paragraph: `lines` text lines, the last one shorter. */
function SkeletonText({ lines = 3, className, animation }: PresetProps & { lines?: number }) {
  return (
    <div className={cn('flex flex-col gap-2', className)} aria-hidden="true">
      {Array.from({ length: lines }, (_, i) => (
        <Skeleton key={i} variant="text" animation={animation} className={i === lines - 1 && lines > 1 ? 'w-3/5' : 'w-full'} />
      ))}
    </div>
  )
}

/** Avatar + two lines (list item, comment, member row). */
function SkeletonAvatar({ className, animation }: PresetProps) {
  return (
    <div className={cn('flex items-center gap-3', className)} aria-hidden="true">
      <Skeleton variant="circular" animation={animation} className="size-9 shrink-0" />
      <div className="flex flex-1 flex-col gap-1.5">
        <Skeleton variant="text" animation={animation} className="w-2/5" />
        <Skeleton variant="text" animation={animation} className="h-3 w-3/5" />
      </div>
    </div>
  )
}

/** KPI card: eyebrow, large value, sub line. */
function SkeletonStat({ className, animation }: PresetProps) {
  return (
    <div className={cn('flex flex-col gap-2 rounded-lg border border-(--border-default) p-5', className)} aria-hidden="true">
      <Skeleton variant="text" animation={animation} className="h-3 w-24" />
      <Skeleton animation={animation} className="h-7 w-32" />
      <Skeleton variant="text" animation={animation} className="h-3 w-20" />
    </div>
  )
}

/** Content card: media block, title, two lines, action. */
function SkeletonCard({ className, animation, media = true }: PresetProps & { media?: boolean }) {
  return (
    <div className={cn('flex flex-col gap-4 rounded-lg border border-(--border-default) p-5', className)} aria-hidden="true">
      {media && <Skeleton animation={animation} className="h-32 w-full" />}
      <div className="flex flex-col gap-2">
        <Skeleton variant="text" animation={animation} className="h-4 w-1/2" />
        <SkeletonText lines={2} animation={animation} />
      </div>
      <Skeleton variant="pill" animation={animation} className="h-8 w-24" />
    </div>
  )
}

/** Table: header band + `rows` × `columns` cells. */
function SkeletonTable({ rows = 5, columns = 4, className, animation }: PresetProps & { rows?: number; columns?: number }) {
  return (
    <div className={cn('overflow-hidden rounded-lg border border-(--border-default)', className)} aria-hidden="true">
      <div className="grid gap-4 border-b border-(--border-default) bg-(--surface-default) px-4 py-3" style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }}>
        {Array.from({ length: columns }, (_, c) => (
          <Skeleton key={c} variant="text" animation={animation} className="h-3 w-2/3" />
        ))}
      </div>
      {Array.from({ length: rows }, (_, r) => (
        <div
          key={r}
          className="grid gap-4 border-b border-(--border-subtle) px-4 py-3.5 last:border-0"
          style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }}
        >
          {Array.from({ length: columns }, (_, c) => (
            <Skeleton key={c} variant="text" animation={animation} className={c === 0 ? 'w-4/5' : 'w-1/2'} />
          ))}
        </div>
      ))}
    </div>
  )
}

const CHART_BARS = [42, 68, 55, 80, 36, 62, 74, 48, 58, 88, 45, 66]

/** Chart: axis label + bar silhouettes. */
function SkeletonChart({ className, animation }: PresetProps) {
  return (
    <div className={cn('flex flex-col gap-3 rounded-lg border border-(--border-default) p-5', className)} aria-hidden="true">
      <Skeleton variant="text" animation={animation} className="h-3 w-32" />
      <div className="flex h-40 items-end gap-2">
        {CHART_BARS.map((h, i) => (
          <Skeleton key={i} animation={animation} className="flex-1 rounded-b-none rounded-t-xs" style={{ height: `${h}%` }} />
        ))}
      </div>
    </div>
  )
}

export { Skeleton, SkeletonText, SkeletonAvatar, SkeletonStat, SkeletonCard, SkeletonTable, SkeletonChart }
