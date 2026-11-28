'use client'

import * as React from 'react'
import { cn } from '@/lib/utils'
import { GRAIN_URL } from './internal/fx'

export interface ObsidianFxProps extends React.HTMLAttributes<HTMLDivElement> {
  /** Specular light colour (CSS colour or token). */
  lightColor?: string
  /** Specular strength, 0–1. */
  intensity?: number
  grain?: boolean
  /** Inner rim light along the edges. */
  fresnel?: boolean
}

/**
 * Polished dark-glass surface with a pointer-tracked specular highlight,
 * rim light and fine grain. Always renders on the graphite canvas, in both
 * themes, like a physical material swatch.
 */
const ObsidianFx = React.forwardRef<HTMLDivElement, ObsidianFxProps>(
  (
    { lightColor = 'var(--accent-text)', intensity = 0.5, grain = true, fresnel = true, children, className, style, onPointerMove, onPointerLeave, ...props },
    forwardedRef,
  ) => {
    const ref = React.useRef<HTMLDivElement>(null)
    React.useImperativeHandle(forwardedRef, () => ref.current as HTMLDivElement)

    const handleMove = (e: React.PointerEvent<HTMLDivElement>) => {
      onPointerMove?.(e)
      const el = ref.current
      if (!el) return
      const rect = el.getBoundingClientRect()
      el.style.setProperty('--fx-px', `${e.clientX - rect.left}px`)
      el.style.setProperty('--fx-py', `${e.clientY - rect.top}px`)
    }

    return (
      <div
        ref={ref}
        data-fx="obsidian"
        onPointerMove={handleMove}
        onPointerLeave={onPointerLeave}
        className={cn('group/obsidian relative isolate overflow-hidden bg-(--graphite-950) text-(--graphite-50)', className)}
        style={
          {
            '--fx-light': `color-mix(in oklab, ${lightColor} ${Math.round(intensity * 60)}%, transparent)`,
            backgroundImage: 'linear-gradient(145deg, var(--graphite-800) 0%, var(--graphite-950) 45%, var(--graphite-900) 100%)',
            ...style,
          } as React.CSSProperties
        }
        {...props}
      >
        <span
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 -z-0 rounded-[inherit] opacity-0 transition-opacity duration-300 group-hover/obsidian:opacity-100"
          style={{ background: 'radial-gradient(240px circle at var(--fx-px, 50%) var(--fx-py, 50%), var(--fx-light), transparent 70%)' }}
        />
        {fresnel && (
          <span
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 rounded-[inherit]"
            style={{
              boxShadow:
                'inset 0 1px 0 color-mix(in oklab, var(--graphite-50) 16%, transparent), inset 0 0 0 1px color-mix(in oklab, var(--graphite-50) 6%, transparent), inset 0 -24px 48px -24px color-mix(in oklab, var(--graphite-950) 80%, transparent)',
            }}
          />
        )}
        {grain && (
          <span
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 rounded-[inherit] opacity-[0.07] mix-blend-screen"
            style={{ backgroundImage: GRAIN_URL }}
          />
        )}
        <div className="relative">{children}</div>
      </div>
    )
  },
)
ObsidianFx.displayName = 'ObsidianFx'

export { ObsidianFx }
