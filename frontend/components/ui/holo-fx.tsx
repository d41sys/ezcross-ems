'use client'

import * as React from 'react'
import { cn } from '@/lib/utils'

export interface HoloFxProps extends React.HTMLAttributes<HTMLDivElement> {
  /** Foil strength while hovered, 0–1. At rest the foil shows at a third of this. */
  intensity?: number
}

/**
 * Holographic foil: an iridescent band (energy palette) that slides with the
 * pointer, plus a soft glare. Pointer position is written to CSS variables,
 * so moving never re-renders React.
 */
const HoloFx = React.forwardRef<HTMLDivElement, HoloFxProps>(
  ({ intensity = 0.45, children, className, style, onPointerMove, onPointerLeave, ...props }, forwardedRef) => {
    const ref = React.useRef<HTMLDivElement>(null)
    React.useImperativeHandle(forwardedRef, () => ref.current as HTMLDivElement)

    const handleMove = (e: React.PointerEvent<HTMLDivElement>) => {
      onPointerMove?.(e)
      const el = ref.current
      if (!el) return
      const rect = el.getBoundingClientRect()
      el.style.setProperty('--fx-px', `${((e.clientX - rect.left) / rect.width) * 100}%`)
      el.style.setProperty('--fx-py', `${((e.clientY - rect.top) / rect.height) * 100}%`)
    }

    const handleLeave = (e: React.PointerEvent<HTMLDivElement>) => {
      onPointerLeave?.(e)
      ref.current?.style.setProperty('--fx-px', '50%')
      ref.current?.style.setProperty('--fx-py', '50%')
    }

    return (
      <div
        ref={ref}
        data-fx="holo"
        onPointerMove={handleMove}
        onPointerLeave={handleLeave}
        className={cn('group/holo relative isolate overflow-hidden', className)}
        style={{ '--fx-i': intensity, ...style } as React.CSSProperties}
        {...props}
      >
        {children}
        <span
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 z-10 rounded-[inherit] opacity-[calc(var(--fx-i)/3)] transition-[opacity,background-position] duration-300 ease-out group-hover/holo:opacity-[var(--fx-i)] group-hover/holo:duration-100"
          style={{
            backgroundImage:
              'linear-gradient(115deg, transparent 20%, color-mix(in oklab, var(--node-pv) 55%, transparent) 36%, color-mix(in oklab, var(--accent-text) 55%, transparent) 46%, color-mix(in oklab, var(--node-bess) 55%, transparent) 56%, color-mix(in oklab, var(--status-violet, var(--info-solid)) 45%, transparent) 66%, transparent 80%)',
            backgroundSize: '280% 280%',
            backgroundPosition: 'var(--fx-px, 50%) var(--fx-py, 50%)',
            mixBlendMode: 'color',
          }}
        />
        <span
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 z-10 rounded-[inherit] opacity-0 transition-opacity duration-300 group-hover/holo:opacity-100"
          style={{
            background:
              'radial-gradient(circle at var(--fx-px, 50%) var(--fx-py, 50%), color-mix(in oklab, var(--text-default) 9%, transparent), transparent 50%)',
          }}
        />
      </div>
    )
  },
)
HoloFx.displayName = 'HoloFx'

export { HoloFx }
