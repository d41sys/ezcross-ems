'use client'

import * as React from 'react'
import { cn } from '@/lib/utils'
import type { FxSpeed } from './internal/fx'

export interface RevealFxProps extends React.HTMLAttributes<HTMLDivElement> {
  speed?: FxSpeed | number
  /** Seconds to wait after entering the viewport. */
  delay?: number
  /** Distance travelled upward while revealing, in rem. */
  translateY?: number
  /** Controlled mode: reveal when true, hide when false. Omit to reveal on first scroll into view. */
  trigger?: boolean
}

const DURATION: Record<FxSpeed, number> = { fast: 450, medium: 700, slow: 1100 }

/** Fade + rise + unblur when the element scrolls into view (or when `trigger` flips). */
const RevealFx = React.forwardRef<HTMLDivElement, RevealFxProps>(
  ({ speed = 'medium', delay = 0, translateY = 0.75, trigger, className, style, ...props }, forwardedRef) => {
    const ref = React.useRef<HTMLDivElement>(null)
    React.useImperativeHandle(forwardedRef, () => ref.current as HTMLDivElement)
    const [inView, setInView] = React.useState(false)
    const revealed = trigger ?? inView

    React.useEffect(() => {
      if (trigger !== undefined) return
      const el = ref.current
      if (!el) return
      const observer = new IntersectionObserver(
        ([entry]) => {
          if (entry.isIntersecting) {
            setInView(true)
            observer.disconnect()
          }
        },
        { threshold: 0.15 },
      )
      observer.observe(el)
      return () => observer.disconnect()
    }, [trigger])

    const ms = typeof speed === 'number' ? speed : DURATION[speed]

    return (
      <div
        ref={ref}
        data-fx="reveal"
        data-revealed={revealed || undefined}
        className={cn('transition-[opacity,transform,filter] ease-[cubic-bezier(0.22,1,0.36,1)]', className)}
        style={{
          opacity: revealed ? 1 : 0,
          transform: revealed ? 'none' : `translateY(${translateY}rem)`,
          filter: revealed ? 'none' : 'blur(6px)',
          transitionDuration: `${ms}ms`,
          transitionDelay: revealed ? `${delay}s` : '0s',
          ...style,
        }}
        {...props}
      />
    )
  },
)
RevealFx.displayName = 'RevealFx'

export { RevealFx }
