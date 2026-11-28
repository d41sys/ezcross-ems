'use client'

import * as React from 'react'
import { cn } from '@/lib/utils'
import { FX_CHANNEL_A, FX_CHANNEL_B, type FxSpeed } from './internal/fx'

export interface GlitchFxProps extends React.HTMLAttributes<HTMLDivElement> {
  /** Burst tempo: how long one glitch burst lasts. */
  speed?: FxSpeed
  /** ms between bursts when running continuously. */
  interval?: number
  /** `instant`: bursts every `interval`; `hover`: bursts while hovered or focused. */
  trigger?: 'instant' | 'hover'
}

/** Burst share of the cycle is fixed in the keyframes (~14%), so tempo scales the period. */
const BURST_PERIOD: Record<FxSpeed, number> = { slow: 5200, medium: 3600, fast: 2200 }

/**
 * Digital glitch: short bursts of slice clipping, jitter and RGB split on the
 * element itself — no duplicated children, visible on light and dark surfaces.
 */
const GlitchFx = React.forwardRef<HTMLDivElement, GlitchFxProps>(
  ({ speed = 'medium', interval, trigger = 'instant', className, style, ...props }, ref) => {
    const period = trigger === 'hover' ? BURST_PERIOD[speed] / 4 : interval ?? BURST_PERIOD[speed]

    return (
      <div
        ref={ref}
        data-fx="glitch"
        className={cn(
          'inline-block will-change-transform',
          trigger === 'instant'
            ? 'animate-[fx-glitch_var(--fx-dur)_steps(1,end)_infinite]'
            : 'hover:animate-[fx-glitch_var(--fx-dur)_steps(1,end)_infinite] focus-within:animate-[fx-glitch_var(--fx-dur)_steps(1,end)_infinite]',
          className,
        )}
        style={
          {
            '--fx-a': FX_CHANNEL_A,
            '--fx-b': FX_CHANNEL_B,
            '--fx-dur': `${period}ms`,
            ...style,
          } as React.CSSProperties
        }
        {...props}
      />
    )
  },
)
GlitchFx.displayName = 'GlitchFx'

export { GlitchFx }
