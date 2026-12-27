'use client'

import { useEffect, useState } from 'react'
import { EnvironmentsIcon, Progress, Skeleton, Text } from '@/components/ui'

/**
 * Environment canvas loading screen: mirrors the dotted workbench canvas, floating chrome
 * geometry, and hairline card grammar so entering an environment feels seamless.
 */
export function EnvLoadingBar() {
  const [pct, setPct] = useState(14)

  useEffect(() => {
    const steps: [number, number][] = [
      [34, 60],
      [58, 90],
      [74, 120],
      [85, 160],
      [92, 220],
      [96, 300],
      [99, 440],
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
      className="look-grid relative flex h-full w-full items-center justify-center overflow-hidden bg-(--surface-canvas)"
    >
      {/* Floating top bar silhouette */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute top-2.5 right-[calc(var(--agent-w,0px)+0.625rem)] left-[calc(var(--side-w,0px)+0.625rem)] flex items-center justify-between gap-2"
      >
        <div className="flex h-7 items-center gap-2 rounded-full border border-(--border-subtle) bg-(--surface-bg) px-3">
          <Skeleton className="size-1.5 rounded-full" />
          <Skeleton className="h-2.5 w-14 rounded" />
        </div>
        <div className="flex items-center gap-1.5">
          <div className="flex h-8 items-center rounded-[8px] border border-(--border-subtle) bg-(--surface-bg) px-3">
            <Skeleton className="h-2.5 w-20 rounded" />
          </div>
          <div className="flex h-8 w-8 items-center justify-center rounded-[8px] border border-(--border-subtle) bg-(--surface-bg)">
            <Skeleton className="h-2.5 w-3.5 rounded" />
          </div>
          <div className="flex h-8 items-center rounded-[8px] border border-(--border-subtle) bg-(--surface-bg) px-3">
            <Skeleton className="h-2.5 w-14 rounded" />
          </div>
        </div>
      </div>

      {/* Floating left editor dock silhouette */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute top-14 left-[calc(var(--side-w,0px)+0.625rem)] flex flex-col gap-1.5 rounded-xl border border-(--border-subtle) bg-(--surface-bg) p-1.5"
      >
        {Array.from({ length: 5 }, (_, i) => (
          <Skeleton key={i} className="size-7 rounded-md" />
        ))}
      </div>

      {/* Centered compact hairline loading card */}
      <div className="flex w-72 flex-col gap-3 rounded-xl border border-(--border-default) bg-(--surface-bg) p-4 shadow-none">
        <div className="flex items-center gap-2.5">
          <span
            aria-hidden="true"
            className="flex size-8 shrink-0 items-center justify-center rounded-[8px] border border-(--interactive-selected-border) bg-(--interactive-selected-bg) text-(--accent-text)"
          >
            <EnvironmentsIcon className="size-4" />
          </span>
          <div className="min-w-0 flex-1">
            <div className="flex items-center justify-between gap-2">
              <Text size="xs" weight="semibold" className="text-(--text-default)">
                Loading environment
              </Text>
              <Text as="span" size="xs" mono tone="muted" className="tabular-nums">
                {pct}%
              </Text>
            </div>
            <Text size="xs" tone="muted" className="mt-0.5 text-[11px]" truncate>
              Preparing topology &amp; energy assets…
            </Text>
          </div>
        </div>
        <Progress value={pct} size="sm" className="w-full" aria-hidden="true" />
      </div>

      {/* Floating bottom view-toggle silhouette */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute bottom-2.5 left-[calc(var(--side-w,0px)+0.625rem)] flex items-center gap-1 rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-1"
      >
        <Skeleton className="size-6 rounded-[6px]" />
        <Skeleton className="size-6 rounded-[6px]" />
        <Skeleton className="size-6 rounded-[6px]" />
      </div>
    </div>
  )
}
