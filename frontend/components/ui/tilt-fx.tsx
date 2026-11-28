'use client'

import * as React from 'react'
import { cn } from '@/lib/utils'

export interface TiltFxProps extends React.HTMLAttributes<HTMLDivElement> {
  /** Maximum tilt in degrees. */
  maxTilt?: number
  /** Show a soft glare that follows the pointer. */
  glare?: boolean
}

/**
 * Pointer-driven 3D tilt. Writes CSS variables directly (no re-render per
 * move); eases back to rest on leave. Disabled for coarse pointers and
 * reduced motion.
 */
const TiltFx = React.forwardRef<HTMLDivElement, TiltFxProps>(
  ({ maxTilt = 8, glare = true, children, className, style, onPointerMove, onPointerLeave, ...props }, forwardedRef) => {
    const ref = React.useRef<HTMLDivElement>(null)
    React.useImperativeHandle(forwardedRef, () => ref.current as HTMLDivElement)
    const frame = React.useRef<number | null>(null)

    React.useEffect(() => () => {
      if (frame.current) cancelAnimationFrame(frame.current)
    }, [])

    const handleMove = (e: React.PointerEvent<HTMLDivElement>) => {
      onPointerMove?.(e)
      if (e.pointerType !== 'mouse' || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
      const el = ref.current
      if (!el) return
      const rect = el.getBoundingClientRect()
      const px = (e.clientX - rect.left) / rect.width
      const py = (e.clientY - rect.top) / rect.height
      if (frame.current) cancelAnimationFrame(frame.current)
      frame.current = requestAnimationFrame(() => {
        el.style.setProperty('--fx-rx', `${(0.5 - py) * 2 * maxTilt}deg`)
        el.style.setProperty('--fx-ry', `${(px - 0.5) * 2 * maxTilt}deg`)
        el.style.setProperty('--fx-px', `${px * 100}%`)
        el.style.setProperty('--fx-py', `${py * 100}%`)
        el.dataset.active = 'true'
      })
    }

    const handleLeave = (e: React.PointerEvent<HTMLDivElement>) => {
      onPointerLeave?.(e)
      const el = ref.current
      if (!el) return
      if (frame.current) cancelAnimationFrame(frame.current)
      el.style.setProperty('--fx-rx', '0deg')
      el.style.setProperty('--fx-ry', '0deg')
      delete el.dataset.active
    }

    return (
      <div className="[perspective:900px]">
        <div
          ref={ref}
          data-fx="tilt"
          onPointerMove={handleMove}
          onPointerLeave={handleLeave}
          className={cn(
            'group/tilt relative [transform-style:preserve-3d] [transform:rotateX(var(--fx-rx,0deg))_rotateY(var(--fx-ry,0deg))]',
            'transition-transform duration-500 ease-[cubic-bezier(0.22,1,0.36,1)] data-[active=true]:duration-100',
            className,
          )}
          style={style}
          {...props}
        >
          {children}
          {glare && (
            <span
              aria-hidden="true"
              className="pointer-events-none absolute inset-0 rounded-[inherit] opacity-0 transition-opacity duration-300 group-data-[active=true]/tilt:opacity-100"
              style={{
                background:
                  'radial-gradient(circle at var(--fx-px, 50%) var(--fx-py, 50%), color-mix(in oklab, var(--text-default) 10%, transparent), transparent 55%)',
              }}
            />
          )}
        </div>
      </div>
    )
  },
)
TiltFx.displayName = 'TiltFx'

export { TiltFx }
