'use client'

import * as React from 'react'
import { motion, useReducedMotion, type HTMLMotionProps } from 'framer-motion'
import { cn } from '@/lib/utils'

export interface FadeInProps extends Omit<HTMLMotionProps<'div'>, 'children'> {
  children: React.ReactNode
  className?: string
  /** ms or seconds delay before transition begins */
  delay?: number
  /** transition duration (seconds or ms) */
  duration?: number
  /** initial translate direction */
  direction?: 'up' | 'left' | 'right' | 'down' | 'none'
  /** y offset in px (convenience prop matching motion/fade-in) */
  y?: number
  /** fraction of element visible before triggering */
  threshold?: number
}

export function FadeIn({
  children,
  className = '',
  delay = 0,
  duration = 0.28,
  direction = 'up',
  y,
  ...props
}: FadeInProps) {
  const reduceMotion = useReducedMotion()
  const delaySec = delay > 10 ? delay / 1000 : delay
  const durationSec = duration > 10 ? duration / 1000 : duration
  const initialY =
    y !== undefined
      ? y
      : direction === 'up'
        ? 10
        : direction === 'down'
          ? -10
          : 0
  const initialX =
    direction === 'left' ? -10 : direction === 'right' ? 10 : 0

  return (
    <motion.div
      className={className}
      initial={reduceMotion ? false : { opacity: 0, x: initialX, y: initialY }}
      animate={{ opacity: 1, x: 0, y: 0 }}
      transition={
        reduceMotion
          ? { duration: 0 }
          : {
              duration: durationSec,
              delay: delaySec,
              ease: [0.22, 1, 0.36, 1],
            }
      }
      {...props}
    >
      {children}
    </motion.div>
  )
}
FadeIn.displayName = 'FadeIn'

export interface StaggerListProps extends Omit<HTMLMotionProps<'div'>, 'children'> {
  children: React.ReactNode
  className?: string
  staggerDelay?: number
}

const container = {
  hidden: { opacity: 0 },
  show: (staggerDelay: number) => ({
    opacity: 1,
    transition: {
      staggerChildren: staggerDelay,
    },
  }),
}

export const staggerItem = {
  hidden: { opacity: 0, y: 6 },
  show: {
    opacity: 1,
    y: 0,
    transition: {
      duration: 0.24,
      ease: [0.22, 1, 0.36, 1] as const,
    },
  },
}

export function StaggerList({
  children,
  className,
  staggerDelay = 0.04,
  ...props
}: StaggerListProps) {
  const reduceMotion = useReducedMotion()
  return (
    <motion.div
      className={className}
      variants={container}
      initial={reduceMotion ? false : 'hidden'}
      animate="show"
      custom={reduceMotion ? 0 : staggerDelay}
      {...props}
    >
      {children}
    </motion.div>
  )
}
StaggerList.displayName = 'StaggerList'

export function StaggerItem({
  children,
  className,
  ...props
}: {
  children: React.ReactNode
  className?: string
} & Omit<HTMLMotionProps<'div'>, 'children'>) {
  const reduceMotion = useReducedMotion()
  return (
    <motion.div
      variants={reduceMotion ? undefined : staggerItem}
      className={className}
      {...props}
    >
      {children}
    </motion.div>
  )
}
StaggerItem.displayName = 'StaggerItem'

/**
 * A page's native scroll container with dynamic top/bottom faded scroll edges.
 * Key it by route so each page starts at the top; a new page shows at once.
 */
export function PageScrollArea({ children }: { children: React.ReactNode }) {
  const scrollRef = React.useRef<HTMLDivElement>(null)
  const [fade, setFade] = React.useState<{ top: boolean; bottom: boolean }>({ top: false, bottom: false })

  const updateFade = React.useCallback(() => {
    const el = scrollRef.current
    if (!el) return
    const top = el.scrollTop > 4
    const bottom = el.scrollTop + el.clientHeight < el.scrollHeight - 4
    setFade((prev) => (prev.top === top && prev.bottom === bottom ? prev : { top, bottom }))
  }, [])

  React.useEffect(() => {
    const el = scrollRef.current
    if (!el) return
    updateFade()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(updateFade)
    observer.observe(el)
    if (el.firstElementChild) observer.observe(el.firstElementChild)
    return () => observer.disconnect()
  }, [updateFade])

  return (
    <div
      ref={scrollRef}
      onScroll={updateFade}
      data-testid="dashboard-route-content"
      className={cn(
        'h-full min-h-0 overflow-y-auto rounded-[inherit]',
        fade.top && fade.bottom && '[mask-image:linear-gradient(to_bottom,transparent,black_20px,black_calc(100%-20px),transparent)]',
        fade.top && !fade.bottom && '[mask-image:linear-gradient(to_bottom,transparent,black_20px,black)]',
        !fade.top && fade.bottom && '[mask-image:linear-gradient(to_bottom,black,black_calc(100%-20px),transparent)]',
      )}
    >
      <div className="flow-root h-full">{children}</div>
    </div>
  )
}
