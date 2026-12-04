'use client'

import { ArrowUpRightWorkbenchIcon, Badge, Button, Text } from '@/components/ui'
import { formatDateTime } from '@/lib/formatters'
import type { EnvironmentRun } from '@/lib/api/environments'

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
      <div className="rounded-[8px] border border-dashed border-(--border-subtle) px-3 py-3 text-center">
        <Text size="xs" tone="muted">
          No runs include this building yet.
        </Text>
      </div>
    )
  }
  return (
    <div className="flex flex-col gap-2">
      <ul aria-label="Runs of this building" className="flex flex-col gap-1.5">
        {runs.slice(0, VISIBLE_RUNS).map((run) => (
          <li
            key={run.id}
            className="flex items-center justify-between gap-2.5 rounded-[8px] border border-(--border-subtle) bg-(--surface-subtle)/50 px-3 py-2 transition-colors duration-150 hover:border-(--border-default)"
          >
            <div className="flex min-w-0 flex-col gap-1">
              <div className="flex min-w-0 items-center gap-2">
                <Text size="xs" weight="semibold" truncate>
                  {run.algorithm}
                </Text>
                <Badge status={run.status.toLowerCase()} size="xs" className="shrink-0" />
              </div>
              <Text size="xs" tone="muted" className="text-[11px] tabular-nums" truncate>
                R-{run.id} · {formatDateTime(run.created_at)}
              </Text>
            </div>
            {onOpenRun ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 shrink-0 gap-1 rounded-[6px] border-(--border-default) bg-(--surface-bg) px-2 text-xs text-(--text-soft) hover:text-(--text-default) [&_svg]:size-3"
                aria-label={`Open results of run R-${run.id}`}
                disabled={run.status !== 'COMPLETED'}
                onClick={() => onOpenRun(run)}
              >
                <span>Results</span>
                <ArrowUpRightWorkbenchIcon aria-hidden="true" />
              </Button>
            ) : null}
          </li>
        ))}
      </ul>
      {runs.length > VISIBLE_RUNS ? (
        <Text size="xs" tone="muted" className="px-0.5">
          + {runs.length - VISIBLE_RUNS} older {runs.length - VISIBLE_RUNS === 1 ? 'run' : 'runs'}
        </Text>
      ) : null}
    </div>
  )
}
