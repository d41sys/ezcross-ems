'use client'

import * as React from 'react'
import { cn } from '@/lib/utils'
import { GRAIN_URL } from './internal/fx'

export interface LiquidFxProps extends React.HTMLAttributes<HTMLDivElement> {
  /** Blob colours (CSS colours or tokens). Defaults to the brand/energy palette. */
  colors?: string[]
  /** Motion multiplier: 2 = twice as fast. */
  speed?: number
  /** Blob opacity, 0–1. */
  intensity?: number
}

const DEFAULT_COLORS = [
  'var(--interactive-primary-bg)',
  'var(--node-bess)',
  'var(--accent-text)',
  'var(--node-pv)',
]

/** Placement + drift vector per blob; percentages keep the motion proportional to the container. */
const BLOBS = [
  { top: '-20%', left: '-10%', size: '75%', dx: '28%', dy: '18%', dur: 11 },
  { top: '30%', left: '45%', size: '70%', dx: '-24%', dy: '-20%', dur: 13 },
  { top: '-25%', left: '55%', size: '60%', dx: '-18%', dy: '26%', dur: 9 },
  { top: '45%', left: '-5%', size: '65%', dx: '22%', dy: '-16%', dur: 15 },
]

/** Slow, soft colour field for hero/empty surfaces. Content sits above on a readable layer. */
const LiquidFx = React.forwardRef<HTMLDivElement, LiquidFxProps>(
  ({ colors = DEFAULT_COLORS, speed = 1, intensity = 0.4, children, className, style, ...props }, ref) => (
    <div
      ref={ref}
      data-fx="liquid"
      className={cn('relative isolate overflow-hidden bg-(--surface-bg)', className)}
      style={style}
      {...props}
    >
      <div aria-hidden="true" className="pointer-events-none absolute inset-0 -z-10 blur-3xl">
        {BLOBS.slice(0, Math.max(1, colors.length)).map((blob, i) => (
          <span
            key={i}
            className="absolute aspect-square rounded-full animate-[fx-drift_var(--fx-dur)_ease-in-out_infinite]"
            style={
              {
                top: blob.top,
                left: blob.left,
                width: blob.size,
                background: colors[i % colors.length],
                opacity: intensity,
                '--fx-dx': blob.dx,
                '--fx-dy': blob.dy,
                '--fx-dur': `${blob.dur / speed}s`,
                animationDelay: `${-i * 2.5}s`,
              } as React.CSSProperties
            }
          />
        ))}
      </div>
      {/* Grain keeps the gradient from banding and adds material. */}
      <span
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 -z-10 opacity-[0.08] mix-blend-multiply dark:mix-blend-screen"
        style={{ backgroundImage: GRAIN_URL }}
      />
      {children}
    </div>
  ),
)
LiquidFx.displayName = 'LiquidFx'

export { LiquidFx }
