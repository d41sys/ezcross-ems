'use client'

import * as React from 'react'
import { cn } from '@/lib/utils'
import { GRAIN_URL, GRAIN_URL_COLOR, type FxSpeed } from './internal/fx'

export interface NoiseFxProps extends React.HTMLAttributes<HTMLDivElement> {
  /** Grain strength, 0–1. */
  opacity?: number
  /** Keep the noise's colour instead of greyscale. */
  colorize?: boolean
  speed?: FxSpeed
  /** Freeze the grain (still respects reduced motion). */
  still?: boolean
}

const DURATION: Record<FxSpeed, string> = { slow: '1.6s', medium: '0.9s', fast: '0.45s' }

/** Animated film grain over any surface. */
const NoiseFx = React.forwardRef<HTMLDivElement, NoiseFxProps>(
  ({ opacity = 0.12, colorize = false, speed = 'medium', still = false, children, className, style, ...props }, ref) => (
    <div ref={ref} data-fx="noise" className={cn('relative isolate overflow-hidden', className)} style={style} {...props}>
      {children}
      <span
        aria-hidden="true"
        className={cn(
          'pointer-events-none absolute -inset-1/2 z-10 mix-blend-multiply dark:mix-blend-screen',
          !still && 'animate-[fx-grain_var(--fx-dur)_steps(6,end)_infinite]',
        )}
        style={
          {
            backgroundImage: colorize ? GRAIN_URL_COLOR : GRAIN_URL,
            opacity,
            '--fx-dur': DURATION[speed],
          } as React.CSSProperties
        }
      />
    </div>
  ),
)
NoiseFx.displayName = 'NoiseFx'

export { NoiseFx }
