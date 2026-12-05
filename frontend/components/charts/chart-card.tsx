'use client'

import * as React from 'react'
import { BarChart3, RefreshCw } from '@/components/ui/solar-icons'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { EmptyState } from '@/components/ui/empty-state'
import { Legend, type LegendItem } from '@/components/ui/legend'
import { Skeleton } from '@/components/ui/skeleton'
import { cn } from '@/lib/utils'

const SKELETON_BARS = [42, 68, 55, 80, 36, 62, 74, 48, 58, 88, 45, 66]

export interface ChartCardProps extends Omit<React.HTMLAttributes<HTMLElement>, 'title'> {
  title: React.ReactNode
  description?: React.ReactNode
  /** Right-aligned header controls (range toggles, selects, export). */
  actions?: React.ReactNode
  /** Series key under the header: `Legend` items or a custom node. Hidden while a state replaces the chart. */
  legend?: LegendItem[] | React.ReactNode
  /** Plot area height; states keep it so the card never jumps. `'fill'` stretches card and plot to the parent's height. */
  height?: number | string | 'fill'
  loading?: boolean
  error?: React.ReactNode
  onRetry?: () => void
  /** `true` shows "No data yet"; a node replaces the empty-state title. */
  empty?: boolean | React.ReactNode
  contentClassName?: string
  children?: React.ReactNode
}

export function ChartCard({
  title,
  description,
  actions,
  legend,
  height = 400,
  loading = false,
  error = null,
  onRetry,
  empty = false,
  className,
  contentClassName,
  children,
  ...props
}: ChartCardProps) {
  const showChart = !error && !loading && !empty
  const fill = height === 'fill'

  return (
    <Card
      as="section"
      rounded="xl"
      className={cn('min-w-0 border-(--border-default) bg-(--surface-bg) shadow-none', fill && 'flex h-full flex-col', className)}
      {...props}
    >
      {/* Narrow cards: actions drop below the title instead of squeezing it into a one-word column. */}
      <CardHeader action={actions} className="flex-wrap gap-y-3 [&>:first-child]:basis-56">
        <CardTitle>{title}</CardTitle>
        {description && <CardDescription>{description}</CardDescription>}
      </CardHeader>

      <CardContent className={cn('flex flex-col gap-3', fill && 'min-h-0 flex-1', contentClassName)}>
        {showChart && legend != null && (Array.isArray(legend) ? <Legend items={legend} /> : legend)}
        <div className={cn('relative min-w-0', fill && 'min-h-48 flex-1')} style={fill ? undefined : { height }}>
          {error ? (
            <div className="flex h-full items-center justify-center">
              <Alert
                variant="danger"
                title="Chart unavailable"
                description={error}
                action={
                  onRetry ? (
                    <Button variant="outline" size="sm" onClick={onRetry}>
                      <RefreshCw aria-hidden="true" />
                      Retry
                    </Button>
                  ) : undefined
                }
                className="w-full max-w-md"
              />
            </div>
          ) : loading ? (
            <div role="status" aria-label="Loading chart" className="flex h-full items-end gap-2">
              {SKELETON_BARS.map((barHeight, index) => (
                <Skeleton key={index} className="flex-1 rounded-b-none rounded-t-xs" style={{ height: `${barHeight}%` }} />
              ))}
            </div>
          ) : empty ? (
            <EmptyState
              variant="dashed"
              size="compact"
              icon={<BarChart3 aria-hidden="true" />}
              title={empty === true ? 'No data yet' : empty}
              className="h-full"
            />
          ) : (
            children
          )}
        </div>
      </CardContent>
    </Card>
  )
}
