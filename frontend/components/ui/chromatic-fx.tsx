'use client'

import * as React from 'react'
import { cn } from '@/lib/utils'
import { FX_CHANNEL_A, FX_CHANNEL_B, type FxSpeed } from './internal/fx'

export interface ChromaticFxProps extends React.HTMLAttributes<HTMLDivElement> {
  /** Channel offset in px. */
  aberration?: number
  /** Breathe continuously instead of only on hover/focus. */
  animate?: boolean
  speed?: FxSpeed
  /** Split channels vertically instead of horizontally. */
  vertical?: boolean
}

const DURATION: Record<FxSpeed, string> = { slow: '2.6s', medium: '1.6s', fast: '0.7s' }

/**
 * RGB split on text via coloured text-shadows: works on any background and
 * theme, never duplicates children, inherits to every text descendant.
 */
const ChromaticFx = React.forwardRef<HTMLDivElement, ChromaticFxProps>(
  ({ aberration = 3, animate = false, speed = 'medium', vertical = false, className, style, ...props }, ref) => {
    const axis = vertical ? 'y' : 'x'
    const offset = vertical ? `0 calc(var(--fx-ab) * -1) var(--fx-a), 0 var(--fx-ab) var(--fx-b)` : `calc(var(--fx-ab) * -1) 0 var(--fx-a), var(--fx-ab) 0 var(--fx-b)`

    return (
      <div
        ref={ref}
        data-fx="chromatic"
        data-animate={animate || undefined}
        className={cn(
          'inline-block transition-[text-shadow] duration-200 ease-out [text-shadow:0_0_transparent]',
          animate
            ? axis === 'x'
              ? 'animate-[fx-chroma-x_var(--fx-dur)_ease-in-out_infinite]'
              : 'animate-[fx-chroma-y_var(--fx-dur)_ease-in-out_infinite]'
            : 'hover:[text-shadow:var(--fx-offset)] focus-within:[text-shadow:var(--fx-offset)]',
          className,
        )}
        style={
          {
            '--fx-ab': `${aberration}px`,
            '--fx-a': FX_CHANNEL_A,
            '--fx-b': FX_CHANNEL_B,
            '--fx-dur': DURATION[speed],
            '--fx-offset': offset,
            ...style,
          } as React.CSSProperties
        }
        {...props}
      />
    )
  },
)
ChromaticFx.displayName = 'ChromaticFx'

export { ChromaticFx }
