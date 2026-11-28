'use client'

import * as React from 'react'
import { cn } from '@/lib/utils'

export interface MatrixFxProps extends React.HTMLAttributes<HTMLDivElement> {
  /** Fall speed multiplier. */
  speed?: number
  /** Drop colours: CSS colours or `var(--token)` strings, resolved at runtime. */
  colors?: string[]
  /** Dot size in px. */
  size?: number
  /** Gap between dots in px. */
  spacing?: number
  /** Share of columns with an active drop, 0–1. */
  density?: number
  /** Trail length in dots. */
  trail?: number
}

interface Drop {
  y: number
  velocity: number
  color: string
}

/** Resolve `var(--x)` (optionally nested) against an element's computed style. */
function resolveColor(el: HTMLElement, color: string): string {
  const match = color.match(/^var\((--[\w-]+)\)$/)
  if (!match) return color
  return getComputedStyle(el).getPropertyValue(match[1]).trim() || getComputedStyle(el).color
}

/**
 * Dot-matrix data rain on canvas: a dim dot grid with bright drops falling
 * down random columns, each trailing a fading tail. Pauses off-screen;
 * reduced motion renders a single static frame.
 */
const MatrixFx = React.forwardRef<HTMLDivElement, MatrixFxProps>(
  (
    { speed = 1, colors = ['var(--accent-text)'], size = 3, spacing = 4, density = 0.35, trail = 10, children, className, ...props },
    forwardedRef,
  ) => {
    const ref = React.useRef<HTMLDivElement>(null)
    const canvasRef = React.useRef<HTMLCanvasElement>(null)
    React.useImperativeHandle(forwardedRef, () => ref.current as HTMLDivElement)
    const colorKey = colors.join('|')
    // Token colours differ per theme: bump this when <html class> changes so the effect re-resolves them.
    const [themeKey, setThemeKey] = React.useState('')
    React.useEffect(() => {
      const root = document.documentElement
      const observer = new MutationObserver(() => setThemeKey(root.className))
      observer.observe(root, { attributes: true, attributeFilter: ['class'] })
      return () => observer.disconnect()
    }, [])

    React.useEffect(() => {
      const container = ref.current
      const canvas = canvasRef.current
      const ctx = canvas?.getContext('2d')
      if (!container || !canvas || !ctx) return

      const palette = colors.map(c => resolveColor(container, c))
      const dim = resolveColor(container, 'var(--text-muted)')
      const pitch = size + spacing
      let cols = 0
      let rows = 0
      let drops: (Drop | null)[] = []
      let raf = 0
      let last = performance.now()
      let visible = true
      const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches

      const spawn = (): Drop => ({
        y: -Math.random() * rows,
        velocity: (6 + Math.random() * 10) * speed,
        color: palette[Math.floor(Math.random() * palette.length)],
      })

      const resize = () => {
        const dpr = window.devicePixelRatio || 1
        const { width, height } = container.getBoundingClientRect()
        canvas.width = Math.round(width * dpr)
        canvas.height = Math.round(height * dpr)
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
        cols = Math.ceil(width / pitch)
        rows = Math.ceil(height / pitch)
        drops = Array.from({ length: cols }, () => (Math.random() < density ? spawn() : null))
        if (reduced) draw(0)
      }

      const draw = (dt: number) => {
        ctx.clearRect(0, 0, canvas.width, canvas.height)
        ctx.globalAlpha = 0.14
        ctx.fillStyle = dim
        for (let c = 0; c < cols; c++) {
          for (let r = 0; r < rows; r++) ctx.fillRect(c * pitch, r * pitch, size, size)
        }
        for (let c = 0; c < cols; c++) {
          const drop = drops[c]
          if (!drop) {
            if (Math.random() < density * dt * 0.6) drops[c] = spawn()
            continue
          }
          drop.y += drop.velocity * dt
          const head = Math.floor(drop.y)
          ctx.fillStyle = drop.color
          for (let t = 0; t < trail; t++) {
            const r = head - t
            if (r < 0 || r >= rows) continue
            ctx.globalAlpha = t === 0 ? 1 : 0.75 * (1 - t / trail)
            ctx.fillRect(c * pitch, r * pitch, size, size)
          }
          if (head - trail > rows) drops[c] = Math.random() < density ? spawn() : null
        }
        ctx.globalAlpha = 1
      }

      const tick = (now: number) => {
        const dt = Math.min((now - last) / 1000, 0.05)
        last = now
        if (visible) draw(dt)
        raf = requestAnimationFrame(tick)
      }

      resize()
      const resizeObserver = new ResizeObserver(resize)
      resizeObserver.observe(container)
      const intersection = new IntersectionObserver(([entry]) => {
        visible = entry.isIntersecting
      })
      intersection.observe(container)
      if (!reduced) raf = requestAnimationFrame(tick)

      return () => {
        cancelAnimationFrame(raf)
        resizeObserver.disconnect()
        intersection.disconnect()
      }
      // colorKey stands in for the colours array identity.
      // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [colorKey, themeKey, size, spacing, density, trail, speed])

    return (
      <div ref={ref} data-fx="matrix" className={cn('relative isolate overflow-hidden', className)} {...props}>
        <canvas ref={canvasRef} aria-hidden="true" className="pointer-events-none absolute inset-0 -z-10 size-full" />
        {children}
      </div>
    )
  },
)
MatrixFx.displayName = 'MatrixFx'

export { MatrixFx }
