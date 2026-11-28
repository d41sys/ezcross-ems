'use client'

import * as React from 'react'
import { cn } from '@/lib/utils'

export interface ShineFxProps extends React.HTMLAttributes<HTMLDivElement> {
  /** Seconds per cycle (sweep + rest). */
  speed?: number
  disabled?: boolean
  /** Sweep right-to-left. */
  inverse?: boolean
  /** Band strength, 0–1. */
  intensity?: number
}

/**
 * Periodic light sweep across any content. The band is drawn in the text
 * colour at low alpha, so it reads on light and dark surfaces alike.
 */
const ShineFx = React.forwardRef<HTMLDivElement, ShineFxProps>(
  ({ speed = 3.2, disabled = false, inverse = false, intensity = 0.14, children, className, style, ...props }, ref) => (
    <div ref={ref} data-fx="shine" className={cn('relative isolate overflow-hidden', className)} style={style} {...props}>
      {children}
      {!disabled && (
        <span
          aria-hidden="true"
          className={cn(
            'pointer-events-none absolute inset-0 z-10 animate-[fx-shine_var(--fx-dur)_cubic-bezier(0.45,0,0.2,1)_infinite]',
            inverse && '-scale-x-100',
          )}
          style={
            {
              '--fx-dur': `${speed}s`,
              backgroundImage: `linear-gradient(105deg, transparent 30%, color-mix(in oklab, var(--text-default) ${Math.round(intensity * 100)}%, transparent) 50%, transparent 70%)`,
            } as React.CSSProperties
          }
        />
      )}
    </div>
  ),
)
ShineFx.displayName = 'ShineFx'

export { ShineFx }
