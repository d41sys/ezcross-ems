'use client'

import React, { useEffect, useState, useRef } from 'react'
import { cn } from '@/lib/utils'
import { Text } from './text'

export interface CountFxProps extends React.HTMLAttributes<HTMLSpanElement> {
  value: number
  speed?: number
  duration?: number
  easing?: 'linear' | 'ease-out' | 'ease-in-out'
  format?: (value: number) => string
  separator?: string
  decimals?: number
  className?: string
  children?: React.ReactNode
}

const getEasing = (p: number, type: CountFxProps['easing']): number => {
  switch (type) {
    case 'linear':
      return p
    case 'ease-in-out':
      return p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2
    default:
      return 1 - Math.pow(1 - p, 3) // ease-out cubic
  }
}

const CountFx: React.FC<CountFxProps> = ({
  value,
  speed,
  duration,
  easing = 'ease-out',
  format,
  separator,
  decimals,
  className,
  children,
  ...rest
}) => {
  // duration can be passed in seconds (e.g. 0.8) or ms (800)
  const resolvedSpeed =
    speed ??
    (duration !== undefined
      ? duration <= 10
        ? duration * 1000
        : duration
      : 1000)

  const [display, setDisplay] = useState(value)
  const prevRef = useRef(value)
  const rafRef = useRef<number | undefined>(undefined)

  const fmt =
    format ??
    ((v: number) => {
      let s = decimals !== undefined ? v.toFixed(decimals) : v.toString()
      if (separator) {
        const [int, dec] = s.split('.')
        s =
          int.replace(/\B(?=(\d{3})+(?!\d))/g, separator) +
          (dec ? `.${dec}` : '')
      }
      return s
    })

  useEffect(() => {
    if (value === prevRef.current) return
    const start = prevRef.current
    const diff = value - start
    let startTime: number | undefined

    const animate = (ts: number) => {
      if (startTime === undefined) startTime = ts
      const p = Math.min((ts - startTime) / resolvedSpeed, 1)
      const ep = getEasing(p, easing)
      const cur = start + diff * ep
      setDisplay(
        decimals !== undefined ? parseFloat(cur.toFixed(decimals)) : Math.floor(cur),
      )
      if (p < 1) {
        rafRef.current = requestAnimationFrame(animate)
      } else {
        setDisplay(value)
        prevRef.current = value
      }
    }

    if (rafRef.current !== undefined) cancelAnimationFrame(rafRef.current)
    rafRef.current = requestAnimationFrame(animate)
    return () => {
      if (rafRef.current !== undefined) cancelAnimationFrame(rafRef.current)
    }
  }, [value, resolvedSpeed, easing, decimals])

  return (
    <Text variant="numeric" as="span" className={cn(className)} {...rest}>
      {fmt(display)}
      {children}
    </Text>
  )
}
CountFx.displayName = 'CountFx'

export { CountFx }
