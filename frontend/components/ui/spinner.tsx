'use client'

import * as React from 'react'
import { cn } from '@/lib/utils'
import { Text } from './text'

export type SpinnerVariant =
  | 'matrix'
  | 'orbit'
  | 'bars'
  | 'pulse'
  | 'dots'
  | 'ring'
  | 'wave'
  | 'quad'
  | 'dual'
  | 'line'
  | 'clock'
  | 'flip'

export interface SpinnerProps extends React.HTMLAttributes<HTMLSpanElement> {
  size?: 'xs' | 's' | 'sm' | 'm' | 'md' | 'l' | 'lg' | 'xl'
  /**
   * - `matrix` 3×3 dot grid, diagonal wave (default)
   * - `orbit` 3×3 dot grid, a light runs around the edge
   * - `bars` three meter bars rising and falling
   * - `pulse` radar ping around a core dot
   * - `dots` three dots hopping in turn
   * - `ring` thin arc turning on a faint track
   * - `wave` five thin bars rippling left to right
   * - `quad` 2×2 squares lighting up clockwise
   * - `dual` two arcs turning in opposite directions
   * - `line` a segment sliding along a hairline track (wider than tall)
   * - `clock` a hand sweeping inside a ring
   * - `flip` a square flipping over its axes
   */
  variant?: SpinnerVariant
  ariaLabel?: string
  /** Optional label displayed next to or below the spinner */
  label?: React.ReactNode
  /** If true, wraps the spinner in a centered container */
  center?: boolean
}

/** Box size in px per size token. */
const SIZE_PX: Record<NonNullable<SpinnerProps['size']>, number> = {
  xs: 12,
  s: 16,
  sm: 16,
  m: 20,
  md: 24,
  l: 32,
  lg: 32,
  xl: 40,
}

// Diagonal wave: top-left → bottom-right.
const MATRIX_DELAYS = [0, 80, 160, 80, 160, 240, 160, 240, 320]
// Clockwise around the edge; the centre cell stays still (-1).
const ORBIT_ORDER = [0, 1, 2, 7, -1, 3, 6, 5, 4]

function DotGrid({ px, delays, period }: { px: number; delays: number[]; period: number }) {
  const dot = Math.max(2, Math.round(px * 0.19 * 4) / 4)
  return (
    <>
      {delays.map((delay, index) => (
        <span
          key={index}
          aria-hidden="true"
          className={cn(
            'rounded-full bg-current',
            delay < 0 ? 'opacity-25' : 'motion-safe:animate-dot-wave motion-reduce:opacity-80',
          )}
          style={{
            width: dot,
            height: dot,
            animationDelay: delay >= 0 ? `${delay}ms` : undefined,
            animationDuration: delay >= 0 ? `${period}ms` : undefined,
          }}
        />
      ))}
    </>
  )
}

function Spinner({
  size = 'sm',
  variant = 'matrix',
  ariaLabel = 'Loading',
  label,
  center = false,
  className,
  style,
  ...props
}: SpinnerProps) {
  const px = SIZE_PX[size] ?? SIZE_PX.sm
  const accessibleName = typeof label === 'string' ? label : ariaLabel
  const stroke = px >= 32 ? 3 : 2

  let body: React.ReactNode
  let layout = 'inline-flex items-center justify-center'

  switch (variant) {
    case 'orbit':
      layout = 'inline-grid grid-cols-3 grid-rows-3 place-items-center'
      body = <DotGrid px={px} delays={ORBIT_ORDER.map((step) => (step < 0 ? -1 : step * 110))} period={880} />
      break
    case 'bars':
      layout = 'inline-flex items-center justify-center gap-[12%]'
      body = [0, 140, 280].map((delay) => (
        <span
          key={delay}
          aria-hidden="true"
          className="h-full w-[18%] origin-center rounded-full bg-current motion-safe:animate-spinner-bar motion-reduce:scale-y-75"
          style={{ animationDelay: `${delay}ms` }}
        />
      ))
      break
    case 'pulse':
      body = (
        <>
          <span aria-hidden="true" className="absolute inset-0 rounded-full border border-current motion-safe:animate-spinner-radar" />
          <span
            aria-hidden="true"
            className="absolute inset-0 rounded-full border border-current motion-safe:animate-spinner-radar"
            style={{ animationDelay: '600ms' }}
          />
          <span aria-hidden="true" className="size-[30%] rounded-full bg-current" />
        </>
      )
      layout = 'relative inline-flex items-center justify-center'
      break
    case 'dots':
      layout = 'inline-flex items-center justify-center gap-[14%]'
      body = [0, 150, 300].map((delay) => (
        <span
          key={delay}
          aria-hidden="true"
          className="aspect-square w-[22%] rounded-full bg-current motion-safe:animate-spinner-hop motion-reduce:opacity-80"
          style={{ animationDelay: `${delay}ms` }}
        />
      ))
      break
    case 'ring':
      body = (
        <span
          aria-hidden="true"
          className="size-full rounded-full border-current/20 border-t-current motion-safe:animate-spin"
          style={{ borderWidth: stroke, borderTopColor: 'currentColor', animationDuration: '700ms' }}
        />
      )
      break
    case 'wave':
      layout = 'inline-flex items-center justify-center gap-[8%]'
      body = [0, 90, 180, 270, 360].map((delay) => (
        <span
          key={delay}
          aria-hidden="true"
          className="h-3/4 w-[11%] origin-center rounded-full bg-current motion-safe:animate-spinner-bar motion-reduce:scale-y-75"
          style={{ animationDelay: `${delay}ms` }}
        />
      ))
      break
    case 'quad':
      // Clockwise: top-left, top-right, bottom-right, bottom-left. Gap/padding in px:
      // percentage gaps collapse the grid tracks to 0.
      body = (
        <span className="grid size-full grid-cols-2 grid-rows-2" style={{ gap: Math.max(1, px * 0.14), padding: px * 0.08 }}>
          {[0, 150, 450, 300].map((delay) => (
        <span
          key={delay}
          aria-hidden="true"
          className="size-full rounded-[2px] bg-current motion-safe:animate-dot-wave motion-reduce:opacity-80"
          style={{ animationDelay: `${delay}ms`, animationDuration: '600ms' }}
        />
          ))}
        </span>
      )
      break
    case 'dual':
      layout = 'relative inline-flex items-center justify-center'
      body = (
        <>
          <span
            aria-hidden="true"
            className="absolute inset-0 rounded-full border-transparent motion-safe:animate-spin"
            style={{ borderWidth: stroke, borderTopColor: 'currentColor', animationDuration: '900ms' }}
          />
          <span
            aria-hidden="true"
            className="absolute inset-[25%] rounded-full border-transparent opacity-60 motion-safe:animate-spin"
            style={{ borderWidth: stroke, borderBottomColor: 'currentColor', animationDuration: '700ms', animationDirection: 'reverse' }}
          />
        </>
      )
      break
    case 'line':
      layout = 'relative inline-flex items-center overflow-hidden'
      body = (
        <>
          <span aria-hidden="true" className="absolute inset-x-0 h-0.5 rounded-full bg-current opacity-20" />
          <span
            aria-hidden="true"
            className="absolute h-0.5 w-2/5 rounded-full bg-current motion-safe:animate-spinner-slide motion-reduce:left-[30%]"
          />
        </>
      )
      break
    case 'clock':
      layout = 'relative inline-flex items-center justify-center'
      body = (
        <>
          <span aria-hidden="true" className="absolute inset-0 rounded-full border-current opacity-40" style={{ borderWidth: stroke }} />
          <span
            aria-hidden="true"
            className="absolute left-1/2 top-[18%] h-[32%] origin-bottom -translate-x-1/2 rounded-full bg-current motion-safe:animate-spin"
            style={{ width: stroke, animationDuration: '1.2s' }}
          />
          <span aria-hidden="true" className="size-[16%] rounded-full bg-current" />
        </>
      )
      break
    case 'flip':
      layout = 'inline-flex items-center justify-center [perspective:120px]'
      body = (
        <span
          aria-hidden="true"
          className="size-[62%] rounded-[3px] bg-current motion-safe:animate-spinner-flip motion-reduce:opacity-80"
        />
      )
      break
    default:
      layout = 'inline-grid grid-cols-3 grid-rows-3 place-items-center'
      body = <DotGrid px={px} delays={MATRIX_DELAYS} period={850} />
  }

  const indicator = (
    <span
      role="status"
      aria-label={accessibleName}
      data-variant={variant}
      className={cn('shrink-0 text-(--accent-text)', layout, className)}
      style={{ width: variant === 'line' ? px * 2 : px, height: px, ...style }}
      {...props}
    >
      {body}
    </span>
  )

  if (center) {
    return (
      <div className="flex h-32 flex-col items-center justify-center gap-2.5">
        {indicator}
        {label && <Text as="span" variant="eyebrow">{label}</Text>}
      </div>
    )
  }

  if (label) {
    return (
      <div className="inline-flex items-center gap-2">
        {indicator}
        <Text as="span" variant="eyebrow">{label}</Text>
      </div>
    )
  }

  return indicator
}

export { Spinner }
