'use client'

import { TriangleAlert } from 'lucide-react'
import { Button, Text } from '@/components/ui'
import { formatDateTime } from '@/lib/formatters'
import { cn } from '@/lib/utils'
import type { EnvironmentRun } from '@/lib/api/environments'

const RUN_STATUS_LABEL: Record<EnvironmentRun['status'], string> = {
  QUEUED: 'Queued',
  PENDING: 'Pending',
  RUNNING: 'Running',
  COMPLETED: 'Completed',
  FAILED: 'Failed',
}

/** Runs listed before the rest collapse into a count. */
const VISIBLE_RUNS = 5

export interface BuildingRunResultsProps {
  /** Runs of this building only, newest first. */
  runs: readonly EnvironmentRun[]
  /** Open one run's results. Without it the rows are read-only. */
  onOpenRun?: (run: EnvironmentRun) => void
}

/** The building's runs under its configuration: what ran, how it ended, and a way into the results. */
export function BuildingRunResults({ runs, onOpenRun }: BuildingRunResultsProps) {
  if (runs.length === 0) {
    return (
      <Text size="sm" tone="muted">
        No runs include this building yet.
      </Text>
    )
  }
  return (
    <div className="flex flex-col gap-2.5">
      <ul aria-label="Runs of this building" className="flex flex-col gap-2.5">
        {runs.slice(0, VISIBLE_RUNS).map((run) => {
          const failed = run.status === 'FAILED'
          return (
            <li key={run.id} className="flex items-center justify-between gap-3">
              <div className="flex min-w-0 flex-col gap-0.5">
                <div className="flex min-w-0 items-center gap-2">
                  <Text size="sm" weight="medium" truncate>
                    {run.algorithm}
                  </Text>
                  <span
                    className={cn(
                      'flex shrink-0 items-center gap-1 text-xs text-(--text-muted)',
                      failed && 'font-medium text-(--danger-foreground)'
                    )}
                  >
                    {failed ? <TriangleAlert className="size-3" aria-hidden="true" /> : null}
                    {RUN_STATUS_LABEL[run.status]}
                  </span>
                </div>
                <Text size="xs" tone="muted" className="tabular-nums" truncate>
                  R-{run.id} · {formatDateTime(run.created_at)}
                </Text>
              </div>
              {onOpenRun ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="shrink-0"
                  aria-label={`Open results of run R-${run.id}`}
                  disabled={run.status !== 'COMPLETED'}
                  onClick={() => onOpenRun(run)}
                >
                  Results
                </Button>
              ) : null}
            </li>
          )
        })}
      </ul>
      {runs.length > VISIBLE_RUNS ? (
        <Text size="xs" tone="muted">
          + {runs.length - VISIBLE_RUNS} older {runs.length - VISIBLE_RUNS === 1 ? 'run' : 'runs'}
        </Text>
      ) : null}
    </div>
  )
}
