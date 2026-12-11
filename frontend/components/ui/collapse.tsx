'use client'

import * as React from 'react'
import { cn } from '@/lib/utils'

export interface CollapseProps extends React.HTMLAttributes<HTMLDivElement> {
  /** Expanded when true. Content stays mounted so the height can animate both ways. */
  open: boolean
  /** Class for the inner content wrapper (spacing belongs here, not on the collapsing box). */
  innerClassName?: string
  /**
   * Mount children on first open instead of immediately (heavy bodies such as code blocks
   * cost nothing while collapsed). Once mounted they stay mounted so closing animates too.
   */
  lazy?: boolean
  /**
   * After opening, scroll the enclosing block (the collapse's parent: trigger row plus body)
   * into view once the height transition settles — `nearest`, so nothing moves when it is
   * already visible; instant under reduced motion.
   */
  scrollIntoViewOnOpen?: boolean
}

function useScrollIntoViewOnOpen(ref: React.RefObject<HTMLDivElement | null>, open: boolean, enabled: boolean) {
  const wasOpen = React.useRef(open)
  React.useEffect(() => {
    const opened = open && !wasOpen.current
    wasOpen.current = open
    const el = ref.current
    if (!enabled || !opened || !el) return
    const block = el.parentElement ?? el
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false
    const reveal = () => block.scrollIntoView?.({ block: 'nearest', behavior: reduce ? 'auto' : 'smooth' })
    if (reduce || !(parseFloat(getComputedStyle(el).transitionDuration) > 0)) {
      reveal()
      return
    }
    const onEnd = (event: TransitionEvent) => {
      if (event.target !== el || event.propertyName !== 'grid-template-rows') return
      el.removeEventListener('transitionend', onEnd)
      reveal()
    }
    el.addEventListener('transitionend', onEnd)
    return () => el.removeEventListener('transitionend', onEnd)
  }, [ref, open, enabled])
}

/**
 * Height reveal for content that appears on demand — a switch turning on extra fields, a
 * toggle-group choice revealing options, "show more", a disclosure row. Same motion as
 * Accordion: the box grows from 0 to its content height (grid-rows 0fr → 1fr) with a fade,
 * 220ms on --ease-out-soft, instant under reduced motion. Collapsed content is `inert` so it
 * can't be focused or read.
 */
const Collapse = React.forwardRef<HTMLDivElement, CollapseProps>(
  ({ open, className, innerClassName, lazy = false, scrollIntoViewOnOpen = false, children, ...props }, forwardedRef) => {
    const [mounted, setMounted] = React.useState(open || !lazy)
    const [lazyReady, setLazyReady] = React.useState(open || !lazy)
    if (open && !mounted) setMounted(true)
    const ref = React.useRef<HTMLDivElement>(null)
    React.useImperativeHandle(forwardedRef, () => ref.current as HTMLDivElement)

    React.useEffect(() => {
      if (!mounted || lazyReady) return
      // Give freshly mounted lazy children one layout frame at 0fr so the first open glides smoothly.
      let frame2: number | null = null
      const frame1 = requestAnimationFrame(() => {
        frame2 = requestAnimationFrame(() => setLazyReady(true))
      })
      return () => {
        cancelAnimationFrame(frame1)
        if (frame2 !== null) cancelAnimationFrame(frame2)
      }
    }, [mounted, lazyReady])

    const expanded = open && (!lazy || lazyReady)
    // Keyed to `expanded`, not `open`: a lazy body is still at 0fr for its first frames.
    useScrollIntoViewOnOpen(ref, expanded, scrollIntoViewOnOpen)

    return (
      <div
        ref={ref}
        data-slot="collapse"
        data-state={open ? 'open' : 'closed'}
        className={cn(
          'grid transition-[grid-template-rows,opacity] duration-[220ms] ease-(--ease-out-soft) motion-reduce:transition-none',
          expanded ? 'grid-rows-[1fr] opacity-100' : 'grid-rows-[0fr] opacity-0',
          className
        )}
        inert={!open}
        aria-hidden={!open || undefined}
        {...props}
      >
        <div className={cn('min-h-0 overflow-hidden', innerClassName)}>{mounted && children}</div>
      </div>
    )
  }
)
Collapse.displayName = 'Collapse'

export { Collapse }
