'use client'

import { useEffect, useState } from 'react'
import { Progress, Text } from '@/components/ui'

export function EnvLoadingBar() {
  const [pct, setPct] = useState(0)

  useEffect(() => {
    const steps: [number, number][] = [
      [30,  50], [55,  80], [70, 110], [82, 140],
      [90, 180], [95, 230], [98, 300], [99, 420],
    ]
    const timers: ReturnType<typeof setTimeout>[] = []
    let elapsed = 0
    for (const [target, delay] of steps) {
      elapsed += delay
      timers.push(setTimeout(() => setPct(target), elapsed))
    }
    return () => timers.forEach(clearTimeout)
  }, [])

  return (
    <div
      role="status"
      aria-label="Loading environment"
      aria-busy="true"
      className="flex h-full flex-col items-center justify-center gap-5 bg-(--surface-bg)"
    >
      <Progress value={pct} size="sm" className="w-56" aria-hidden="true" />
      <Text size="base" tone="soft" className="text-numeric font-medium">{pct}%</Text>
    </div>
  );
}
