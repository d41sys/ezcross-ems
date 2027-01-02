'use client'

import { memo, useState } from 'react'
import {
  CalendarClock,
  ChevronDown,
  ChevronUp,
  History,
  Pause,
  Play,
  Timer,
  Trash2,
  Trophy,
} from '@/components/ui/solar-icons'
import { isUnderWay, type Schedule } from '@/lib/api/schedules'
import {
  Badge,
  Button,
  Collapse,
  Card,
  CardContent,
  Link,
  Text,
  Timeline,
  type TimelineItem,
} from '@/components/ui'
import { browserTimeZone, formatCurrency, formatDuration, formatRelativeTime } from '@/lib/formatters'
import { formatCron, formatInterval, formatNextRun } from './cron-utils'

export interface ScheduleResultCardProps {
  schedule: Schedule
  /** A run is being asked for. */
  starting?: boolean
  onRunNow: (schedule: Schedule) => void
  onToggle: (schedule: Schedule) => void
  onRequestDelete?: (schedule: Schedule) => void
  onDelete?: (scheduleId: number) => void
}

export const ScheduleResultCard = memo(function ScheduleResultCard({
  schedule,
  starting = false,
  onRunNow,
  onToggle,
  onRequestDelete,
  onDelete,
}: ScheduleResultCardProps) {
  const [showHistory, setShowHistory] = useState(false)

  const service = schedule.templateConfig?.service as string | undefined
  const isOptimization = service === 'optimisation' || service === 'optimization'
  const recentRuns = schedule.recentRuns ?? []
  const lastRun = recentRuns[0]
  const underWay = recentRuns.find(isUnderWay)
  const metrics = lastRun?.status === 'completed' ? lastRun.metrics : undefined
  const metricItems: { label: string; value: string; tone?: 'success' }[] = []
  if (isOptimization) {
    if (typeof metrics?.total_cost_eur === 'number') {
      metricItems.push({ label: 'Energy cost', value: formatCurrency(metrics.total_cost_eur) })
    }
    if (typeof metrics?.aggregator_margin_eur === 'number') {
      metricItems.push({ label: 'Margin', value: formatCurrency(metrics.aggregator_margin_eur), tone: 'success' })
    }
    if (typeof metrics?.self_sufficiency_pct === 'number') {
      metricItems.push({ label: 'Self-sufficiency', value: `${metrics.self_sufficiency_pct.toFixed(1)}%` })
    }
    if (typeof metrics?.peak_reduction_pct === 'number') {
      metricItems.push({ label: 'Peak reduction', value: `${metrics.peak_reduction_pct.toFixed(1)}%` })
    }
  } else {
    if (typeof metrics?.rmse === 'number') metricItems.push({ label: 'RMSE', value: metrics.rmse.toFixed(3) })
    if (typeof metrics?.mae === 'number') metricItems.push({ label: 'MAE', value: metrics.mae.toFixed(3) })
    if (typeof metrics?.r2 === 'number') metricItems.push({ label: 'R²', value: metrics.r2.toFixed(3) })
  }

  const cronLabel = schedule.cronExpression ? formatCron(schedule.cronExpression) : null
  const hasTimeOfDay = schedule.cronExpression != null || (schedule.intervalSeconds ?? 1) % 86_400 === 0
  const otherZone = hasTimeOfDay && schedule.timezone !== browserTimeZone() ? schedule.timezone : null

  const ended = recentRuns.filter((r) => !isUnderWay(r))
  const completedCount = ended.filter((r) => r.status === 'completed').length
  const successRate = ended.length > 0 ? Math.round((completedCount / ended.length) * 100) : null
  const successTone = successRate != null && successRate >= 80 ? 'success' : 'warning'

  const handleDelete = () => {
    if (onRequestDelete) {
      onRequestDelete(schedule)
    } else if (onDelete) {
      onDelete(schedule.id)
    }
  }

  // The API sends `recentRuns` newest first: the five most recent runs, newest on top.
  // Compact rows show only time + label, so the label carries status, duration and detail.
  const timelineItems: TimelineItem[] = recentRuns
    .slice(0, 5)
    .map((run) => {
      const detail = run.errorMessage
        ?? (run.metrics?.rmse != null
          ? `RMSE ${run.metrics.rmse.toFixed(3)}${run.metrics.mae != null ? ` · MAE ${run.metrics.mae.toFixed(3)}` : ''}`
          : null)
      return {
        time: formatRelativeTime(run.createdAt),
        state:
          run.status === 'completed'
            ? 'success'
            : run.status === 'failed'
              ? 'error'
              : run.status === 'cancelled'
                ? 'default'
                : 'active',
        label: (
          <>
            <Badge status={run.status} size="sm" />
            {run.durationSec != null && (
              <Text as="span" mono size="xs" tone="muted" className="ml-2">
                {formatDuration(run.durationSec)}
              </Text>
            )}
            {detail && (
              <Text as="span" size="xs" tone={run.errorMessage ? 'danger' : 'muted'} className="ml-2">
                {detail}
              </Text>
            )}
          </>
        ),
      }
    })

  return (
    <Card>
      <CardContent className="flex flex-col gap-3 p-4">
        {/* Header row: icon, name, cadence meta, actions */}
        <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-3">
          <div className="flex min-w-0 flex-1 basis-64 items-center gap-3">
            <CalendarClock
              className={schedule.enabled ? 'size-4 shrink-0 text-(--text-soft)' : 'size-4 shrink-0 text-(--text-muted)'}
              aria-hidden="true"
            />

            <div className="flex min-w-0 flex-col gap-1">
              <div className="flex min-w-0 items-center gap-2">
                <Text weight="semibold" leading="snug" truncate>
                  {schedule.name}
                </Text>
                {service && (
                  <Badge variant="neutral" size="xs" className="shrink-0">
                    {service}
                  </Badge>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                {schedule.cronExpression ? (
                  <>
                    <Badge variant="neutral" size="xs" mono>
                      {schedule.cronExpression}
                    </Badge>
                    {cronLabel && (
                      <Text size="xs" tone="muted" className="whitespace-nowrap">
                        {cronLabel}
                      </Text>
                    )}
                  </>
                ) : (
                  <Text size="xs" tone="muted" className="whitespace-nowrap">
                    {formatInterval(schedule.intervalSeconds)}
                  </Text>
                )}
                {otherZone && (
                  <Text size="xs" tone="muted" className="whitespace-nowrap">
                    {otherZone.replaceAll('_', ' ')}
                  </Text>
                )}
                {schedule.enabled && (
                  <Text mono size="xs" tone="muted" className="whitespace-nowrap">
                    · {formatNextRun(schedule.nextRunAt)}
                  </Text>
                )}
                {schedule.lastRunExperimentId && (
                  <Link
                    href={`/experiments/${schedule.lastRunExperimentId}/results`}
                    className="whitespace-nowrap text-xs"
                  >
                    Last run #{schedule.lastRunExperimentId}
                  </Link>
                )}
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <Badge status={schedule.enabled ? 'published' : 'paused'} size="sm">
              {schedule.enabled ? 'Active' : 'Paused'}
            </Badge>

            <Button
              type="button"
              variant="outline"
              size="sm"
              loading={starting || underWay != null}
              onClick={() => onRunNow(schedule)}
            >
              Run now
            </Button>

            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              aria-label={schedule.enabled ? 'Pause schedule' : 'Resume schedule'}
              onClick={() => onToggle(schedule)}
            >
              {schedule.enabled ? (
                <Pause className="size-4" aria-hidden="true" />
              ) : (
                <Play className="size-4" aria-hidden="true" />
              )}
            </Button>

            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              className="hover:text-(--danger-solid)"
              aria-label="Delete schedule"
              onClick={handleDelete}
            >
              <Trash2 className="size-4" aria-hidden="true" />
            </Button>
          </div>
        </div>

        {/* Metrics of the last run */}
        {metricItems.length > 0 && (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-(--border-subtle) pt-3">
            {metricItems.map((m) => (
              <div key={m.label} className="flex items-baseline gap-1.5">
                <Text variant="eyebrow" tone="muted" className="text-eyebrow-sm">
                  {m.label}
                </Text>
                <Text mono size="xs" weight="medium">
                  {m.value}
                </Text>
              </div>
            ))}
            {lastRun?.durationSec != null && (
              <div className="ml-auto flex items-center gap-1 text-(--text-muted)">
                <Timer className="size-3" aria-hidden="true" />
                <Text mono size="xs" tone="muted">
                  {formatDuration(lastRun.durationSec)}
                </Text>
              </div>
            )}
          </div>
        )}

        {/* Run summary + run history */}
        {recentRuns.length > 0 && (
          <div className="flex flex-col gap-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <Text size="xs" tone="muted" className="whitespace-nowrap">
                  Last run{' '}
                  <Text as="span" mono weight="medium" tone="soft">
                    {formatRelativeTime(lastRun.createdAt)}
                  </Text>
                </Text>
                {underWay && <Badge status={underWay.status} size="xs" />}
                {successRate != null && (
                  <Text size="xs" tone="muted" className="inline-flex items-center gap-1 whitespace-nowrap">
                    <Trophy
                      className={successTone === 'success' ? 'size-3 text-(--success-foreground)' : 'size-3 text-(--warning-foreground)'}
                      aria-hidden="true"
                    />
                    <Text as="span" mono weight="medium" tone="soft">
                      {successRate}%
                    </Text>
                    success
                  </Text>
                )}
              </div>

              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-7 gap-1 px-2"
                aria-expanded={showHistory}
                onClick={() => setShowHistory((prev) => !prev)}
              >
                <History aria-hidden="true" />
                {recentRuns.length} run{recentRuns.length !== 1 ? 's' : ''}
                {showHistory ? <ChevronUp aria-hidden="true" /> : <ChevronDown aria-hidden="true" />}
              </Button>
            </div>

            <Collapse open={showHistory} lazy className="-mt-2">
              <div className="pt-2">
                <Timeline variant="compact" items={timelineItems} />
              </div>
            </Collapse>
          </div>
        )}
      </CardContent>
    </Card>
  )
})
