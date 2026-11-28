'use client'

import * as React from 'react'
import { motion, AnimatePresence, type HTMLMotionProps } from 'framer-motion'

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
  duration = 0.4,
  direction = 'up',
  y,
  ...props
}: FadeInProps) {
  const delaySec = delay > 10 ? delay / 1000 : delay
  const durationSec = duration > 10 ? duration / 1000 : duration
  const initialY =
    y !== undefined
      ? y
      : direction === 'up'
        ? 16
        : direction === 'down'
          ? -16
          : 0
  const initialX =
    direction === 'left' ? -16 : direction === 'right' ? 16 : 0

  return (
    <motion.div
      className={className}
      initial={{ opacity: 0, x: initialX, y: initialY }}
      animate={{ opacity: 1, x: 0, y: 0 }}
      transition={{
        duration: durationSec,
        delay: delaySec,
        ease: [0.22, 1, 0.36, 1],
      }}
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
  hidden: { opacity: 0, y: 8 },
  show: {
    opacity: 1,
    y: 0,
    transition: {
      duration: 0.35,
      ease: [0.22, 1, 0.36, 1] as const,
    },
  },
}

export function StaggerList({
  children,
  className,
  staggerDelay = 0.05,
  ...props
}: StaggerListProps) {
  return (
    <AnimatePresence>
      <motion.div
        className={className}
        variants={container}
        initial="hidden"
        animate="show"
        custom={staggerDelay}
        {...props}
      >
        {children}
      </motion.div>
    </AnimatePresence>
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
  return (
    <motion.div variants={staggerItem} className={className} {...props}>
      {children}
    </motion.div>
  )
}
StaggerItem.displayName = 'StaggerItem'

/**
 * A page's native scroll container. Key it by route so each page starts at the top; a new page
 * shows at once, with no transition or eased wheel scrolling to wait for.
 */
export function PageScrollArea({ children }: { children: React.ReactNode }) {
  return (
    <div data-testid="dashboard-route-content" className="h-full min-h-0 overflow-y-auto rounded-[inherit]">
      <div className="flow-root h-full">{children}</div>
    </div>
  )
}
