'use client'

import { useEffect, useRef, useState } from 'react'
import Link from 'next/link'
import { ArrowRight, CalendarClock, FlaskConical, Info, Trash2, X } from '@/components/ui/solar-icons'
import {
  Badge,
  Button,
  ConfirmDialog,
  EmptyState,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Stack,
  Spinner,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
  Tooltip,
  TooltipContent,
  TooltipDescription,
  TooltipProvider,
  TooltipTitle,
  TooltipTrigger,
} from '@/components/ui'
import type { ForecastMetric, ForecastTaskRun, ForecastType } from '@/lib/api/forecast-tasks'
import { formatNumber } from '@/lib/formatters'
import { cn } from '@/lib/utils'
import { FORECAST_TYPE_LABELS, FORECAST_TYPE_OPTIONS, modelLabel } from './forecast-options'
import { computeSkillScores } from './results/run-data'

const METRIC_ROWS: { id: ForecastMetric; label: string }[] = [
  { id: 'mae', label: 'MAE' },
  { id: 'rmse', label: 'RMSE' },
  { id: 'smape', label: 'sMAPE' },
  { id: 'wql', label: 'WQL' },
]

/** Lowest value per metric across the runs that report it (every metric here is an error: lower is better). */
function bestRunMetrics(runs: ForecastTaskRun[]): Partial<Record<ForecastMetric, number>> {
  const best: Partial<Record<ForecastMetric, number>> = {}
  for (const run of runs) {
    for (const { id } of METRIC_ROWS) {
      const value = run.metrics?.[id]
      if (typeof value !== 'number' || !Number.isFinite(value)) continue
      const current = best[id]
      if (current === undefined || value < current) best[id] = value
    }
  }
  return best
}

/** Short column label: an auto run names its winner ("Auto → Seasonal naive"). */
function runLabel(run: ForecastTaskRun): string {
  if (run.model_id === 'auto') return run.chosen_model_id ? `Auto → ${modelLabel(run.chosen_model_id)}` : 'Auto'
  return run.model_label
}

function formatMetric(value: number): string {
  const abs = Math.abs(value)
  const digits = abs >= 1000 ? 0 : abs >= 100 ? 1 : abs >= 1 ? 2 : 3
  return value.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

const ACTIVE = new Set(['queued', 'running', 'pending'])

/** The next scheduled run as the comparison shows it; `saved` = the task's stored schedule. */
export interface ScheduledRun {
  /** First run time; repeats roll it forward (see `nextScheduledRun`). */
  firstRunAt: Date
  repeatEveryDays: number | null
  saved: boolean
  /** Zone the date is shown in (the schedule's own, not the browser's). */
  timeZone?: string
}

/** First run time, rolled forward by the repeat interval until it is in the future. */
function nextScheduledRun(first: Date, repeatEveryDays: number | null, now: number): Date {
  if (!repeatEveryDays || first.getTime() > now) return first
  const step = repeatEveryDays * 86_400_000
  const periods = Math.ceil((now - first.getTime()) / step)
  return new Date(first.getTime() + periods * step)
}

/** "in 2d 4h", "in 3h 12m", "in 4m 05s"; past times read "due now". */
function formatCountdown(ms: number): string {
  if (ms <= 0) return 'due now'
  const s = Math.floor(ms / 1000)
  const d = Math.floor(s / 86_400)
  const h = Math.floor((s % 86_400) / 3600)
  const m = Math.floor((s % 3600) / 60)
  if (d > 0) return `in ${d}d ${h}h`
  if (h > 0) return `in ${h}h ${m}m`
  return `in ${m}m ${String(s % 60).padStart(2, '0')}s`
}

/** Live countdown to the next scheduled run, with its date and cadence. */
function Countdown({ scheduled }: { scheduled: ScheduledRun }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const tick = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(tick)
  }, [])
  const next = nextScheduledRun(scheduled.firstRunAt, scheduled.repeatEveryDays, now)
  return (
    <Stack gap={0.5} align="end">
      <Text as="span" size="sm" weight="semibold" className="tabular-nums">
        {formatCountdown(next.getTime() - now)}
      </Text>
      <Text as="span" size="xs" tone="muted">
        {next.toLocaleString('en-GB', { weekday: 'short', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: scheduled.timeZone })}
      </Text>
      {scheduled.repeatEveryDays ? (
        <Text as="span" size="xs" tone="muted">
          then every {scheduled.repeatEveryDays === 1 ? 'day' : `${scheduled.repeatEveryDays} days`}
        </Text>
      ) : null}
    </Stack>
  )
}

/** One (i) per column: model, effective settings and ranking notes live in its tooltip. */
function RunInfo({ run }: { run: ForecastTaskRun }) {
  return (
    // Own provider: the rail also renders outside the app shell (stories, tests).
    <TooltipProvider delayDuration={150}>
    <Tooltip>
      <TooltipTrigger asChild>
        <Button variant="ghost" size="icon" className="size-5 p-0 text-(--text-soft) hover:text-(--text-default)" aria-label={`Run ${run.experiment_id} details`}>
          <Info className="size-3.5" aria-hidden="true" />
        </Button>
      </TooltipTrigger>
      <TooltipContent side="bottom" className="max-w-64">
        <TooltipTitle>{runLabel(run)}</TooltipTitle>
        {run.settings && <TooltipDescription>{run.settings}</TooltipDescription>}
        {run.fallback_reason && <TooltipDescription>Fell back: {run.fallback_reason}</TooltipDescription>}
        {run.test_start && run.test_end && (
          <TooltipDescription>
            Test {run.test_start} → {run.test_end}
            {run.horizon_hours ? ` · ${run.horizon_hours} h horizon` : ''}
          </TooltipDescription>
        )}
      </TooltipContent>
    </Tooltip>
    </TooltipProvider>
  )
}

const nextRunLabel = (scheduled: ScheduledRun) =>
  nextScheduledRun(scheduled.firstRunAt, scheduled.repeatEveryDays, Date.now()).toLocaleString('en-GB', {
    weekday: 'short',
    day: '2-digit',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
    timeZone: scheduled.timeZone,
  })

/** "Cancel run": a saved schedule is deleted after a confirmation; an unsaved one just goes away. */
function CancelScheduleButton({
  scheduled,
  saved,
  onCancel,
  cancelling,
}: {
  scheduled: ScheduledRun
  /** A schedule is stored on the task (even if the fields on screen were edited since). */
  saved: boolean
  onCancel: () => Promise<void>
  cancelling: boolean
}) {
  // Next occurrence being cancelled; set when the confirmation opens.
  const [cancelAt, setCancelAt] = useState<string | null>(null)
  return (
    <>
      <Button
        type="button"
        variant="ghost"
        size="sm"
        className="-mr-2 h-8 gap-1 px-2 text-(--text-soft) hover:text-(--danger-foreground)"
        loading={cancelling}
        onClick={() => (saved ? setCancelAt(nextRunLabel(scheduled)) : void onCancel())}
      >
        {!cancelling && <X className="size-3.5" aria-hidden="true" />}
        Cancel run
      </Button>
      <ConfirmDialog
        open={cancelAt != null}
        onOpenChange={(open) => !open && setCancelAt(null)}
        title="Cancel scheduled run"
        itemKind="Next run"
        itemName={cancelAt ?? undefined}
        description={
          scheduled.repeatEveryDays
            ? 'The schedule and every repeat after it are removed. Past runs and their results stay.'
            : 'The scheduled run is removed. Past runs and their results stay.'
        }
        confirmLabel="Cancel run"
        cancelLabel="Keep"
        confirmLoading={cancelling}
        onConfirm={() => {
          void onCancel().then(() => setCancelAt(null))
        }}
      />
    </>
  )
}

/** One line for the run rail: when the saved schedule runs next, with its cancel control. */
export function ScheduleStatus({
  scheduled,
  onCancel,
  cancelling,
  className,
}: {
  scheduled: ScheduledRun
  onCancel: () => Promise<void>
  cancelling: boolean
  className?: string
}) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const tick = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(tick)
  }, [])
  const next = nextScheduledRun(scheduled.firstRunAt, scheduled.repeatEveryDays, now)
  return (
    <div role="status" aria-label="Next scheduled run" className={cn('flex items-center justify-between gap-2', className)}>
      <Stack direction="row" align="center" gap={2} className="min-w-0">
        <CalendarClock className="size-4 shrink-0 text-(--text-muted)" aria-hidden="true" />
        <Text size="xs" tone="soft" truncate>
          Next run{' '}
          <Text as="span" weight="semibold" tone="default" className="tabular-nums">
            {formatCountdown(next.getTime() - now)}
          </Text>
        </Text>
      </Stack>
      <CancelScheduleButton scheduled={scheduled} saved onCancel={onCancel} cancelling={cancelling} />
    </div>
  )
}

/** Shown where runs would be when they could not be read. */
export const RUNS_FAILED = 'The runs of this forecast could not be loaded. Reload the page to try again.'

export interface RunComparisonProps {
  taskId: number | null
  runs: ForecastTaskRun[]
  /** The runs could not be read, so an empty `runs` does not mean there are none. */
  runsFailed?: boolean
  /** The task's current forecast type: the default filter, and the type of the scheduled run. */
  forecastType: ForecastType
  /** Shown as an extra column with a live countdown while a schedule is set. */
  scheduled?: ScheduledRun | null
  /** Cancels the scheduled run (a saved one is deleted after a confirmation). */
  onCancelSchedule?: () => Promise<void>
  cancellingSchedule?: boolean
  /** A schedule is stored on the task: cancelling deletes it, so it always asks first. */
  hasSavedSchedule?: boolean
  /** Deletes a finished or failed run after a confirmation. */
  onDeleteRun?: (experimentId: number) => Promise<void>
  /** Optional seasonal-naive baseline metrics used to show a Skill vs Naive comparison row. */
  baselineMetrics?: Record<string, number> | null
  /** Short label describing the reference baseline (e.g. "vs 24h seasonal naive"). */
  baselineLabel?: string
}

/**
 * Every run of the task side by side, for one forecast type at a time: one column per run (oldest →
 * newest), one row per error metric. The best (lowest) value of each metric is bold in the success tone.
 * A scheduled run adds a column counting down to its start.
 */
export function RunComparison({
  taskId,
  runs,
  runsFailed = false,
  forecastType,
  scheduled = null,
  onCancelSchedule,
  cancellingSchedule = false,
  hasSavedSchedule = false,
  onDeleteRun,
  baselineMetrics = null,
  baselineLabel,
}: RunComparisonProps) {
  const [deleting, setDeleting] = useState<ForecastTaskRun | null>(null)
  const [deleteBusy, setDeleteBusy] = useState(false)
  const scrollRef = useRef<HTMLTableElement>(null)
  // The filter follows the task's type when it changes; the user can still look at another type.
  const [type, setType] = useState<ForecastType>(forecastType)
  const [followedType, setFollowedType] = useState(forecastType)
  if (forecastType !== followedType) {
    setFollowedType(forecastType)
    setType(forecastType)
  }
  const typeOf = (run: ForecastTaskRun): ForecastType => run.forecast_type ?? forecastType
  const counts = new Map<ForecastType, number>()
  for (const run of runs) counts.set(typeOf(run), (counts.get(typeOf(run)) ?? 0) + 1)

  const ordered = runs.filter((run) => typeOf(run) === type).sort((a, b) => a.experiment_id - b.experiment_id)
  const best = bestRunMetrics(ordered)
  const naiveRunMetrics =
    ordered.find(
      (run) =>
        (run.model_id === 'seasonal_naive' || run.chosen_model_id === 'seasonal_naive') &&
        typeof run.metrics?.rmse === 'number' &&
        Number.isFinite(run.metrics.rmse),
    )?.metrics ?? null
  const referenceBaseline = baselineMetrics ?? (naiveRunMetrics as Record<string, number> | null)
  const skillByRunId = new Map<number, number | null>()
  let bestSkill: number | undefined
  for (const run of ordered) {
    let skill: number | null = null
    if (referenceBaseline && run.metrics) {
      skill = computeSkillScores(run.metrics as Record<string, number>, referenceBaseline).rmseSkillPct
    } else if (run.baseline && run.baseline.baseline_mae > 1e-12) {
      skill = (1 - run.baseline.model_mae / run.baseline.baseline_mae) * 100
    }
    skillByRunId.set(run.experiment_id, skill)
    if (skill !== null && Number.isFinite(skill) && (bestSkill === undefined || skill > bestSkill)) {
      bestSkill = skill
    }
  }
  const showSkillRow = bestSkill !== undefined
  const totalMetricRows = METRIC_ROWS.length + (showSkillRow ? 1 : 0)
  const latestFinished = [...ordered].reverse().find((run) => run.status === 'completed')
  const showScheduled = scheduled != null && type === forecastType
  const newest = ordered[ordered.length - 1]?.experiment_id

  // A new run lands on the right; keep it in view.
  useEffect(() => {
    const container = scrollRef.current?.parentElement
    container?.scrollTo?.({ left: container.scrollWidth, behavior: 'smooth' })
  }, [newest, showScheduled])

  return (
    <Stack gap={3}>
      <Stack direction="row" align="center" justify="between" gap={2}>
        <Select value={type} onValueChange={(v) => setType(v as ForecastType)}>
          <SelectTrigger aria-label="Compare runs of type" className="w-auto min-w-0 gap-2">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {FORECAST_TYPE_OPTIONS.map((option) => (
              <SelectItem key={option.id} value={option.id}>
                {option.label} · {counts.get(option.id) ?? 0}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {taskId != null && latestFinished ? (
          <Button asChild variant="ghost" className="gap-1.5 px-3">
            <Link href={`/forecasting/${taskId}/result/${latestFinished.experiment_id}`}>
              View full result
              <ArrowRight className="size-3.5" aria-hidden="true" />
            </Link>
          </Button>
        ) : null}
      </Stack>

      {ordered.length === 0 && !showScheduled ? (
        <EmptyState
          variant="dashed"
          size="compact"
          icon={<FlaskConical />}
          description={
            runs.length === 0
              ? runsFailed ? RUNS_FAILED : 'Press Run forecast: every run lands here as a column so you can compare its metrics.'
              : `No ${FORECAST_TYPE_LABELS[type].toLowerCase()} runs yet.`
          }
        />
      ) : (
        <Table ref={scrollRef} framed aria-label="Run comparison" maxHeightClassName="max-h-none">
          <TableHeader>
            <TableRow>
              <TableHead className="sticky left-0 z-10 bg-(--surface-default)">Metric</TableHead>
              {ordered.map((run) => {
                const active = ACTIVE.has(run.status)
                return (
                  <TableHead key={run.experiment_id} numeric className="min-w-20 align-bottom">
                    <span className="flex flex-col items-end gap-1 py-1.5">
                      <span className="flex items-center gap-1">
                        {taskId != null ? (
                          <Link
                            href={`/forecasting/${taskId}/result/${run.experiment_id}`}
                            className="font-mono text-(--text-default) underline-offset-2 hover:underline"
                          >
                            #{run.experiment_id}
                          </Link>
                        ) : (
                          <span className="font-mono">#{run.experiment_id}</span>
                        )}
                        <RunInfo run={run} />
                        {onDeleteRun && !active && (
                          <Button
                            variant="ghost"
                            size="icon"
                            className="size-5 p-0 text-(--text-soft) hover:text-(--danger-foreground)"
                            aria-label={`Delete run ${run.experiment_id}`}
                            onClick={() => setDeleting(run)}
                          >
                            <Trash2 className="size-3.5" aria-hidden="true" />
                          </Button>
                        )}
                      </span>
                      {active ? (
                        <Badge status="running" size="sm">
                          {run.status === 'running' && run.progress_pct != null ? `${Math.round(run.progress_pct)}%` : run.status}
                        </Badge>
                      ) : run.status === 'failed' ? (
                        <Badge status="failed" size="sm">Failed</Badge>
                      ) : null}
                    </span>
                  </TableHead>
                )
              })}
              {showScheduled && scheduled && (
                <TableHead numeric className="min-w-24 align-bottom">
                  <span className="flex flex-col items-end gap-1 py-1.5">
                    <span className="flex items-center gap-1 text-(--text-default)">
                      <CalendarClock className="size-3.5" aria-hidden="true" />
                      Next run
                    </span>
                    <Badge status={scheduled.saved ? 'scheduled' : 'neutral'} size="sm">
                      {scheduled.saved ? 'Scheduled' : 'Not saved'}
                    </Badge>
                  </span>
                </TableHead>
              )}
            </TableRow>
          </TableHeader>
          <TableBody>
            {METRIC_ROWS.map((metric, rowIndex) => (
              <TableRow key={metric.id}>
                <TableCell className="sticky left-0 z-10 bg-(--surface-default) font-medium">{metric.label}</TableCell>
                {ordered.map((run) => {
                  const value = run.metrics?.[metric.id]
                  const isBest = typeof value === 'number' && ordered.length > 1 && value === best[metric.id]
                  return (
                    <TableCell key={run.experiment_id} numeric>
                      {typeof value === 'number' ? (
                        <Text
                          as="span"
                          size="xs"
                          weight={isBest ? 'semibold' : undefined}
                          tone={isBest ? 'success' : 'default'}
                          className={cn('tabular-nums', isBest && 'font-bold')}
                        >
                          {formatMetric(value)}
                        </Text>
                      ) : ACTIVE.has(run.status) ? (
                        <Spinner size="xs" ariaLabel={`Run ${run.experiment_id} in progress`} className="ml-auto" />
                      ) : (
                        <Text as="span" tone="muted">—</Text>
                      )}
                    </TableCell>
                  )
                })}
                {showScheduled && scheduled && (
                  rowIndex === 0 ? (
                    // One cell spans the metric rows: the countdown until the scheduled run starts.
                    <TableCell numeric rowSpan={totalMetricRows} className="align-middle">
                      <Stack gap={2} align="end">
                        <Countdown scheduled={scheduled} />
                        {onCancelSchedule && (
                          <CancelScheduleButton
                            scheduled={scheduled}
                            saved={hasSavedSchedule}
                            onCancel={onCancelSchedule}
                            cancelling={cancellingSchedule}
                          />
                        )}
                      </Stack>
                    </TableCell>
                  ) : null
                )}
              </TableRow>
            ))}
            {showSkillRow && (
              <TableRow>
                <TableCell
                  className="sticky left-0 z-10 bg-(--surface-default) font-medium"
                  title={baselineLabel ?? 'RMSE skill vs seasonal-naive baseline'}
                >
                  Skill vs Naive
                </TableCell>
                {ordered.map((run) => {
                  const skill = skillByRunId.get(run.experiment_id) ?? null
                  const isBest = skill !== null && ordered.length > 1 && skill === bestSkill && skill > 0
                  return (
                    <TableCell key={run.experiment_id} numeric>
                      {skill !== null && Number.isFinite(skill) ? (
                        <Text
                          as="span"
                          size="xs"
                          weight={isBest ? 'semibold' : undefined}
                          tone={skill > 0 ? 'success' : skill < 0 ? 'danger' : 'default'}
                          className={cn('tabular-nums', isBest && 'font-bold')}
                        >
                          {`${skill > 0 ? '+' : ''}${formatNumber(skill, 1)}%`}
                        </Text>
                      ) : ACTIVE.has(run.status) ? (
                        <Spinner size="xs" ariaLabel={`Run ${run.experiment_id} in progress`} className="ml-auto" />
                      ) : (
                        <Text as="span" tone="muted">—</Text>
                      )}
                    </TableCell>
                  )
                })}
              </TableRow>
            )}
          </TableBody>
        </Table>
      )}

      {onDeleteRun && (
        <ConfirmDialog
          open={deleting != null}
          onOpenChange={(open) => !open && !deleteBusy && setDeleting(null)}
          title="Delete run"
          itemKind="Run"
          itemName={deleting ? `#${deleting.experiment_id} · ${runLabel(deleting)}` : undefined}
          description="The run, its forecast and its metrics are removed from this task and from every result page."
          confirmLoading={deleteBusy}
          onConfirm={() => {
            if (!deleting) return
            setDeleteBusy(true)
            void onDeleteRun(deleting.experiment_id).finally(() => {
              setDeleteBusy(false)
              setDeleting(null)
            })
          }}
        />
      )}

    </Stack>
  )
}
