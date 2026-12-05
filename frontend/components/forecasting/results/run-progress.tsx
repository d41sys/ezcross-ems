'use client'

import { useEffect, useState, type ReactNode } from 'react'
import { Clock3 } from '@/components/ui/solar-icons'
import { Alert, Card, CardContent, Progress, Text, Timeline, type TimelineItem } from '@/components/ui'
import type { Experiment } from '@/lib/api/experiments'
import { formatDuration } from '@/lib/formatters'
import { ExecutionLog } from './execution-log'
import { RUN_STAGES, runStageIndex } from './run-data'

export interface RunProgressProps {
  experiment: Experiment
  /** Recovery actions for a failed run (retry, edit the task). */
  failureActions?: ReactNode
}

/** Live status of a queued/running run — stage steps, elapsed time, progress — and why a failed run stopped. */
export function RunProgress({ experiment, failureActions }: RunProgressProps) {
  const failed = experiment.status === 'failed'
  const live = experiment.status === 'queued' || experiment.status === 'running'
  const stage = runStageIndex(experiment)
  const [now, setNow] = useState(() => Date.now())

  useEffect(() => {
    if (!live) return
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [live])

  const started = new Date(experiment.createdAt).getTime()
  const ended = experiment.completedAt ? new Date(experiment.completedAt).getTime() : now
  const elapsedSec = experiment.durationSec ?? Math.max(0, (ended - started) / 1000)
  const progress = failed ? (experiment.progressPct ?? 0) : experiment.status === 'queued' ? 0 : (experiment.progressPct ?? 0)

  const steps: TimelineItem[] = RUN_STAGES.map((s, index) => ({
    label: s.label,
    description: index === stage ? (failed ? 'Stopped here' : s.active) : s.description,
    state: index < stage ? 'success' : index === stage ? (failed ? 'error' : 'active') : 'default',
  }))

  const current = RUN_STAGES[stage]
  const headline = failed ? `Failed while ${current.label.toLowerCase()}` : `${current.active}…`

  return (
    <div className="flex flex-col gap-4">
      <Card>
        <CardContent className="flex flex-col gap-5 pt-5">
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="flex min-w-0 flex-col gap-1">
              <Text variant="eyebrow">Run status</Text>
              <Text as="h2" variant="subheading" weight="semibold" leading="snug" aria-live="polite">
                {headline}
              </Text>
              <Text size="sm" tone="soft">
                {failed
                  ? 'The worker stopped before results were saved. Check the log below, then retry or adjust the task.'
                  : experiment.status === 'queued'
                    ? 'The run is queued; it starts as soon as a forecasting worker is free. You can leave this page.'
                    : 'Progress streams live from the worker. You can leave this page and come back.'}
              </Text>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <Clock3 className="size-4 text-(--text-muted)" aria-hidden="true" />
              <Text size="sm" tone="soft" className="whitespace-nowrap">
                {experiment.status === 'queued' ? 'In queue' : 'Elapsed'}
              </Text>
              <Text size="sm" weight="semibold" className="whitespace-nowrap tabular-nums" aria-label="Elapsed time">
                {formatDuration(elapsedSec)}
              </Text>
            </div>
          </div>

          <Progress
            value={progress}
            variant={failed ? 'danger' : 'brand'}
            indeterminate={experiment.status === 'queued'}
            label={failed ? 'Progress when the run failed' : 'Run progress'}
            showValue={experiment.status !== 'queued'}
          />

          {/* Stage labels never wrap mid-phrase: narrow columns scroll sideways instead. */}
          <div className="-mx-1 overflow-x-auto px-1 pb-1">
            <Timeline direction="horizontal" items={steps} className="min-w-[40rem]" />
          </div>
        </CardContent>
      </Card>

      {failed && (
        <Alert
          variant="danger"
          title="Run failed"
          description={
            <Text as="span" size="sm" className="break-words">
              {experiment.errorMessage ?? experiment.logs.at(-1) ?? 'The run failed without an error message.'}
            </Text>
          }
          action={failureActions}
        />
      )}

      <ExecutionLog
        logs={experiment.logs}
        live={live}
        bodyClassName="max-h-96"
        emptyMessage={
          experiment.status === 'queued'
            ? 'Queued — the log starts streaming when a worker picks up this run.'
            : experiment.status === 'running'
              ? 'The worker has started; waiting for its first log event.'
              : undefined
        }
      />
    </div>
  )
}
