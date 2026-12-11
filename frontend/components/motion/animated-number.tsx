'use client'

import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { useInView, useMotionValue, useReducedMotion, useSpring, type SpringOptions } from 'framer-motion'

interface AnimatedNumberProps {
  value: number
  format?: (n: number) => string
  springOptions?: SpringOptions
  className?: string
  style?: CSSProperties
}

const defaultSpring: SpringOptions = {
  stiffness: 100,
  damping: 30,
  mass: 1,
}

export function AnimatedNumber({
  value,
  format = (n) => Math.round(n).toLocaleString(),
  springOptions = defaultSpring,
  className,
  style,
}: AnimatedNumberProps) {
  const ref = useRef<HTMLSpanElement>(null)
  const reduceMotion = useReducedMotion()
  const isInView = useInView(ref, { once: true })
  const motionValue = useMotionValue(0)
  const spring = useSpring(motionValue, springOptions)
  const [displayed, setDisplayed] = useState(format(0))

  useEffect(() => {
    if (reduceMotion) return
    if (isInView) {
      motionValue.set(value)
    }
  }, [isInView, value, motionValue, reduceMotion])

  useEffect(() => {
    if (reduceMotion) return
    const unsubscribe = spring.on('change', (latest) => {
      setDisplayed(format(latest))
    })
    return unsubscribe
  }, [spring, format, reduceMotion])

  return (
    <span ref={ref} className={className} style={style}>
      {reduceMotion ? format(value) : displayed}
    </span>
  )
}
