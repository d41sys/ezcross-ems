'use client'

import { useState } from 'react'
import NextLink from 'next/link'
import { useRouter } from 'next/navigation'
import {
  TrendingUp,
  Plus,
  Play,
  Calendar,
  Clock,
  Database,
  Sparkles,
  CheckCircle2,
  AlertCircle,
  Trash2,
  Edit2,
  Eye,
} from '@/components/ui/solar-icons'
import {
  Alert,
  Badge,
  Button,
  DataPagination,
  EmptyState,
  Link,
  PageHeader,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  ConfirmDialog,
  Text,
} from '@/components/ui'
import { type ForecastTask, deleteForecastTask, runForecastTask } from '@/lib/api/forecast-tasks'
import { FORECAST_TYPE_LABELS, FORECAST_TYPE_OPTIONS, modelLabel } from './forecast-options'

/** Both tables (tasks, schedules) show at most this many rows per page. */
const PAGE_SIZE = 5

type ScheduledTask = ForecastTask & {
  schedule_policy: { mode: 'schedule'; firstRunAt: string; timezone: string; repeatEveryDays: number | null }
}

interface ForecastingOverviewProps {
  initialTasks: ForecastTask[]
  token: string
}

/** First run in the schedule's own zone (the next column names it), not the browser's. */
function formatInZone(iso: string, timeZone: string | null | undefined): string {
  const opts: Intl.DateTimeFormatOptions = { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }
  try {
    return new Date(iso).toLocaleString('en-GB', { ...opts, timeZone: timeZone || 'UTC' })
  } catch {
    return new Date(iso).toLocaleString('en-GB', opts)
  }
}

export function ForecastingOverview({ initialTasks, token }: ForecastingOverviewProps) {
  const router = useRouter()
  const [tasks, setTasks] = useState<ForecastTask[]>(initialTasks)
  const [filterType, setFilterType] = useState<string>('all')
  const [taskPage, setTaskPage] = useState(1)
  // Reference time for freshness checks; read once so render stays pure.
  const [now] = useState(() => Date.now())
  const [schedulePage, setSchedulePage] = useState(1)
  const [runningTaskId, setRunningTaskId] = useState<number | null>(null)
  const [deletingTask, setDeletingTask] = useState<ForecastTask | null>(null)
  const [deletePending, setDeletePending] = useState(false)
  const [feedback, setFeedback] = useState<{ variant: 'success' | 'danger'; message: string } | null>(null)

  const filteredTasks = tasks.filter((t) => {
    if (filterType === 'all') return true
    return t.forecast_type === filterType
  })
  const taskPageCount = Math.max(1, Math.ceil(filteredTasks.length / PAGE_SIZE))
  const currentTaskPage = Math.min(taskPage, taskPageCount)
  const pagedTasks = filteredTasks.slice((currentTaskPage - 1) * PAGE_SIZE, currentTaskPage * PAGE_SIZE)

  const scheduledTasks = tasks.filter((t): t is ScheduledTask => t.schedule_policy?.mode === 'schedule')
  const schedulePageCount = Math.max(1, Math.ceil(scheduledTasks.length / PAGE_SIZE))
  const currentSchedulePage = Math.min(schedulePage, schedulePageCount)
  const pagedSchedules = scheduledTasks.slice(
    (currentSchedulePage - 1) * PAGE_SIZE,
    currentSchedulePage * PAGE_SIZE,
  )

  // Metric counts
  const totalTasks = tasks.length
  const activeSchedules = scheduledTasks.length
  const freshCount = tasks.filter((t) => {
    const vt = t.latest_experiment?.valid_through
    if (!vt) return false
    return new Date(vt).getTime() > now
  }).length
  const completedRunsCount = tasks.filter(
    (t) => t.latest_experiment?.status === 'completed' || t.latest_experiment_id != null
  ).length

  async function handleRunNow(task: ForecastTask) {
    setRunningTaskId(task.id)
    setFeedback(null)
    try {
      const res = await runForecastTask(task.id, token)
      setFeedback({ variant: 'success', message: `Forecast run completed for "${task.name}".` })
      router.push(`/forecasting/${task.id}/result/${res.experiment_id}`)
    } catch (err: unknown) {
      const detail = err instanceof Error ? err.message : 'Execution failed'
      setFeedback({ variant: 'danger', message: `Run failed: ${detail}` })
    } finally {
      setRunningTaskId(null)
    }
  }

  async function handleConfirmDelete() {
    if (!deletingTask) return
    setDeletePending(true)
    try {
      await deleteForecastTask(deletingTask.id, token)
      setTasks((prev) => prev.filter((t) => t.id !== deletingTask.id))
      setDeletingTask(null)
    } catch {
      setFeedback({ variant: 'danger', message: 'Failed to delete forecast task.' })
    } finally {
      setDeletePending(false)
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Forecasting workbench"
        description="Create, schedule, profile, and review typed forecasts for demand, generation, and price."
        actions={
          <Button asChild size="sm">
            <NextLink href="/forecasting/new">
              <Plus className="size-4" aria-hidden="true" />
              New forecast
            </NextLink>
          </Button>
        }
        stats={[
          { label: 'Total configurations', value: totalTasks, sublabel: 'Across all 4 types', icon: <TrendingUp />, tone: 'blue' },
          { label: 'Fresh forecasts', value: freshCount, sublabel: 'Valid through horizon', icon: <CheckCircle2 />, tone: 'success' },
          { label: 'Active schedules', value: activeSchedules, sublabel: 'Automated recurring runs', icon: <Calendar />, tone: 'warning' },
          { label: 'Completed runs', value: completedRunsCount, sublabel: 'Available for optimisation', icon: <Sparkles />, tone: 'violet' },
        ]}
      />

      {feedback && (
        <Alert
          role="status"
          size="compact"
          variant={feedback.variant}
          description={feedback.message}
          dismissible
          onDismiss={() => setFeedback(null)}
        />
      )}

      <div>
      {/* Filter toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
        <div className="flex items-center gap-2">
          <Text as="span" size="xs" weight="medium" tone="soft" className="whitespace-nowrap">
            Filter by type:
          </Text>
          <Select
            value={filterType}
            onValueChange={(value) => {
              setFilterType(value)
              setTaskPage(1)
            }}
          >
            <SelectTrigger className="w-44 text-xs" aria-label="Filter by type">
              <SelectValue placeholder="All types" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All types</SelectItem>
              {FORECAST_TYPE_OPTIONS.map((option) => (
                <SelectItem key={option.id} value={option.id}>
                  {option.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>

      {/* Tasks Table / Empty state */}
      {filteredTasks.length === 0 ? (
        <EmptyState
          variant="dashed"
          icon={<TrendingUp />}
          title="No forecast configurations yet"
          description="Build your first forecast for demand, PV, market price, or heat. Once run, results can be directly imported into optimisation."
          action={
            <Button asChild size="sm">
              <NextLink href="/forecasting/new">
                <Plus className="size-4" aria-hidden="true" />
                Create forecast
              </NextLink>
            </Button>
          }
        />
      ) : (
        <>
          <Table framed className="[&_td]:px-2.5 [&_th]:px-2.5">
            <TableHeader>
              <TableRow>
                <TableHead>Forecast name</TableHead>
                <TableHead>Type</TableHead>
                <TableHead>Data & resolution</TableHead>
                <TableHead>Model & metric</TableHead>
                <TableHead>Freshness</TableHead>
                <TableHead>Latest execution</TableHead>
                <TableHead className="text-right">Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {pagedTasks.map((task) => {
                const isFresh =
                  task.latest_experiment?.valid_through &&
                  new Date(task.latest_experiment.valid_through).getTime() > now

                const resolution = task.eda_profile?.resolution || '1h'
                const duration = task.eda_profile?.duration || (task.start_date && task.end_date ? 'Custom range' : 'No data')

                return (
                  <TableRow key={task.id}>
                    <TableCell>
                      <Link
                        href={`/forecasting/${task.id}`}
                        className="text-xs font-medium text-(--text-default)"
                      >
                        {task.name}
                      </Link>
                      {task.target_column && (
                        <Text as="div" size="xs" tone="muted">
                          Target:{' '}
                          <Text as="span" mono>
                            {task.target_column}
                          </Text>
                        </Text>
                      )}
                    </TableCell>
                    <TableCell>
                      <Badge variant={task.forecast_type}>
                        {FORECAST_TYPE_LABELS[task.forecast_type]}
                      </Badge>
                    </TableCell>
                    <TableCell>
                      <div className="flex items-center gap-1.5">
                        <Database className="size-3.5 text-(--text-muted)" aria-hidden="true" />
                        <Text as="span">{task.dataset_id ? `Dataset #${task.dataset_id}` : 'IoE API'}</Text>
                      </div>
                      <Text as="div" size="xs" tone="muted">
                        {resolution} · {duration}
                      </Text>
                    </TableCell>
                    <TableCell>
                      <Text as="div" weight="medium">
                        {modelLabel(task.model_id)}
                      </Text>
                      <Text as="div" className="text-eyebrow-sm text-(--text-muted)">
                        Primary: {task.primary_metric?.toUpperCase() || 'RMSE'}
                      </Text>
                    </TableCell>
                    <TableCell>
                      {/* Live forecasts are Fresh until their last hour passes; backtests on a past test range have
                          no validity window, so a completed one reads "Backtested", not stale. */}
                      {!task.latest_experiment_id ? (
                        <Badge status="queued" size="sm" dot={false} icon={AlertCircle}>
                          Not run
                        </Badge>
                      ) : task.latest_experiment?.status === 'queued' || task.latest_experiment?.status === 'running' ? (
                        <Badge status="running" size="sm" dot={false} icon={Clock} />
                      ) : task.latest_experiment?.status === 'failed' ? (
                        <Badge status="failed" size="sm" dot={false} icon={AlertCircle} />
                      ) : isFresh ? (
                        <Badge status="fresh" size="sm" dot={false} icon={CheckCircle2} />
                      ) : task.latest_experiment?.valid_through ? (
                        <Badge status="stale" size="sm" dot={false} icon={Clock}>
                          Expired
                        </Badge>
                      ) : (
                        <Badge status="completed" size="sm" dot={false} icon={CheckCircle2}>
                          Backtested
                        </Badge>
                      )}
                    </TableCell>
                    <TableCell>
                      {task.latest_experiment_id ? (
                        <Text as="span" size="xs" mono>
                          Run #{task.latest_experiment_id}
                        </Text>
                      ) : (
                        <Text as="span" size="xs" tone="muted">
                          Pending first run
                        </Text>
                      )}
                    </TableCell>
                    <TableCell className="text-right">
                      <div className="flex items-center justify-end gap-0.5">
                        {task.latest_experiment_id ? (
                          <Button asChild variant="ghost" size="icon-sm" title="View results">
                            <NextLink
                              href={`/forecasting/${task.id}/result/${task.latest_experiment_id}`}
                              aria-label="View results"
                            >
                              <Eye className="size-3.5" aria-hidden="true" />
                            </NextLink>
                          </Button>
                        ) : (
                          <Button variant="ghost" size="icon-sm" disabled title="No results yet" aria-label="View results">
                            <Eye className="size-3.5" aria-hidden="true" />
                          </Button>
                        )}
                        <Button
                          variant="ghost"
                          size="icon-sm"
                          loading={runningTaskId === task.id}
                          disabled={!task.dataset_id}
                          onClick={() => handleRunNow(task)}
                          title="Run forecast now"
                          aria-label="Run now"
                        >
                          {runningTaskId !== task.id && <Play className="size-3.5 text-(--success-solid)" aria-hidden="true" />}
                        </Button>
                        <Button asChild variant="ghost" size="icon-sm" title="Edit configuration">
                          <NextLink href={`/forecasting/${task.id}`} aria-label="Edit">
                            <Edit2 className="size-3.5" aria-hidden="true" />
                          </NextLink>
                        </Button>
                        <Button
                          variant="ghost"
                          size="icon-sm"
                          onClick={() => setDeletingTask(task)}
                          title="Delete task"
                          aria-label="Delete"
                        >
                          <Trash2 className="size-3.5 text-(--danger-solid)" aria-hidden="true" />
                        </Button>
                      </div>
                    </TableCell>
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
          {filteredTasks.length > PAGE_SIZE && (
            <DataPagination
              className="mt-3"
              page={currentTaskPage}
              pageCount={taskPageCount}
              onPageChange={setTaskPage}
              total={filteredTasks.length}
              pageSize={PAGE_SIZE}
              itemLabel="tasks"
            />
          )}
        </>
      )}
      </div>

      {/* Recurrence Schedules Section */}
      {activeSchedules > 0 && (
        <div className="space-y-3 pt-4">
          <div>
            <Text as="h2" variant="subheading" weight="semibold" leading="snug">
              Active forecast schedules
            </Text>
            <Text size="xs" tone="soft">
              Recurring forecasts refresh your predictions automatically before optimisation runs.
            </Text>
          </div>

          <div>
            <Table framed>
              <TableHeader>
                <TableRow>
                  <TableHead>Task name</TableHead>
                  <TableHead>Recurrence cadence</TableHead>
                  <TableHead>First / next run</TableHead>
                  <TableHead>Timezone</TableHead>
                  <TableHead className="text-right">Actions</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {pagedSchedules.map((task) => {
                    const sched = task.schedule_policy
                    const days = sched.repeatEveryDays
                    const cadence = !days
                      ? 'One-time'
                      : days === 1
                        ? 'Every day'
                        : `Every ${days} days`

                    return (
                      <TableRow key={task.id}>
                        <TableCell>
                          <Link href={`/forecasting/${task.id}`} className="text-xs text-(--text-default)">
                            {task.name}
                          </Link>
                        </TableCell>
                        <TableCell>
                          <Badge variant="outline">{cadence}</Badge>
                        </TableCell>
                        <TableCell numeric className="text-left">
                          {sched.firstRunAt ? formatInZone(sched.firstRunAt, sched.timezone) : 'Immediate'}
                        </TableCell>
                        <TableCell>
                          {sched.timezone || 'UTC'}
                        </TableCell>
                        <TableCell className="text-right">
                          <Button asChild variant="ghost" size="icon-sm" title="Edit schedule">
                            <NextLink href={`/forecasting/${task.id}`} aria-label={`Edit schedule for ${task.name}`}>
                              <Edit2 className="size-3.5" aria-hidden="true" />
                            </NextLink>
                          </Button>
                        </TableCell>
                      </TableRow>
                    )
                  })}
              </TableBody>
            </Table>
            {scheduledTasks.length > PAGE_SIZE && (
              <DataPagination
                className="mt-3"
                page={currentSchedulePage}
                pageCount={schedulePageCount}
                onPageChange={setSchedulePage}
                total={scheduledTasks.length}
                pageSize={PAGE_SIZE}
                itemLabel="schedules"
              />
            )}
          </div>
        </div>
      )}

      {/* Delete Confirmation Dialog */}
      <ConfirmDialog
        open={deletingTask != null}
        onOpenChange={(open) => {
          if (!open) setDeletingTask(null)
        }}
        title="Delete forecast task"
        itemName={deletingTask?.name || ''}
        itemKind="Forecast task"
        description="This will remove the saved forecast configuration and any active schedules attached to it. Existing experiment results will be preserved."
        onConfirm={handleConfirmDelete}
        confirmLoading={deletePending}
      />
    </div>
  )
}
