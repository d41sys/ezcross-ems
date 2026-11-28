'use client'

import * as React from 'react'

/** Shared easing/duration for chart illustrations (bars, cells, tiles). */
export const CHART_GROW_TRANSITION =
  'duration-500 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none'

/** Per-item stagger in ms, capped so long lists never feel slow. */
export function chartStagger(index: number): React.CSSProperties {
  return { transitionDelay: `${Math.min(index, 12) * 40}ms` }
}

/**
 * `false` on the first paint, `true` one frame later. Elements render their
 * zero state first and transition to the real value, so they grow in on mount
 * and keep transitioning on value changes. With `motion-reduce:transition-none`
 * the final state appears immediately.
 */
export function useGrowIn(): boolean {
  const [grown, setGrown] = React.useState(false)
  React.useEffect(() => {
    const frame = requestAnimationFrame(() => setGrown(true))
    return () => cancelAnimationFrame(frame)
  }, [])
  return grown
}

/** Tracks an element's content-box size; `{ width: 0, height: 0 }` until measured. */
export function useElementSize<T extends HTMLElement>() {
  const ref = React.useRef<T | null>(null)
  const [size, setSize] = React.useState({ width: 0, height: 0 })

  React.useLayoutEffect(() => {
    const element = ref.current
    if (!element) return
    const measure = () =>
      setSize((prev) => {
        const width = element.clientWidth
        const height = element.clientHeight
        return prev.width === width && prev.height === height ? prev : { width, height }
      })
    measure()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    return () => observer.disconnect()
  }, [])

  return [ref, size] as const
}
