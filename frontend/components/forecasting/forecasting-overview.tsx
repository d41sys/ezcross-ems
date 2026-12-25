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
  Search,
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
  Input,
  Link,
  PageHeader,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  ConfirmDialog,
  Text,
  ToggleGroup,
  ToggleGroupItem,
} from '@/components/ui'
import { type ForecastTask, deleteForecastTask, runForecastTask } from '@/lib/api/forecast-tasks'
import { FORECAST_TYPE_LABELS, modelLabel } from './forecast-options'

const TYPE_FILTERS = [
  { id: 'all', label: 'All' },
  { id: 'electric_demand', label: 'Demand' },
  { id: 'pv_generation', label: 'Solar PV' },
  { id: 'market_price', label: 'Price' },
  { id: 'heat_demand', label: 'Heat' },
] as const

/** Both tables (tasks, schedules) show at most this many rows per page. */
const PAGE_SIZE = 5

type ScheduledTask = ForecastTask & {
  schedule_policy: { mode: 'schedule'; firstRunAt: string; timezone: string; repeatEveryDays: number | null }
}

interface ForecastingOverviewProps {
  initialTasks: ForecastTask[]
  token: string
  /** The list could not be read: say so instead of counting nothing and offering a first forecast. */
  loadFailed?: boolean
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

export function ForecastingOverview({ initialTasks, token, loadFailed = false }: ForecastingOverviewProps) {
  const router = useRouter()
  const [tasks, setTasks] = useState<ForecastTask[]>(initialTasks)
  const [filterType, setFilterType] = useState<string>('all')
  const [searchQuery, setSearchQuery] = useState('')
  const [taskPage, setTaskPage] = useState(1)
  // Reference time for freshness checks; read once so render stays pure.
  const [now] = useState(() => Date.now())
  const [schedulePage, setSchedulePage] = useState(1)
  const [runningTaskId, setRunningTaskId] = useState<number | null>(null)
  const [deletingTask, setDeletingTask] = useState<ForecastTask | null>(null)
  const [deletePending, setDeletePending] = useState(false)
  const [feedback, setFeedback] = useState<{ variant: 'success' | 'danger'; message: string } | null>(null)

  const needle = searchQuery.trim().toLowerCase()
  const filteredTasks = tasks.filter((t) => {
    if (filterType !== 'all' && t.forecast_type !== filterType) return false
    if (!needle) return true
    return (
      t.name.toLowerCase().includes(needle) ||
      (t.target_column ?? '').toLowerCase().includes(needle) ||
      modelLabel(t.model_id).toLowerCase().includes(needle)
    )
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
    <div className="flex flex-col gap-3">
      <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) px-4 py-3.5 shadow-none">
        <PageHeader
          size="sm"
          title="Forecasting workbench"
          description="Create, schedule, profile, and review typed forecasts for demand, generation, and price."
          actions={
            <Button asChild size="sm">
              <NextLink href="/forecasting/new">
                <Plus aria-hidden="true" />
                New forecast
              </NextLink>
            </Button>
          }
          stats={[
            { label: 'Total configurations', value: loadFailed ? '–' : totalTasks, sublabel: 'Across all 4 types', icon: <TrendingUp />, tone: 'blue' },
            { label: 'Fresh forecasts', value: loadFailed ? '–' : freshCount, sublabel: 'Valid through horizon', icon: <CheckCircle2 />, tone: 'success' },
            { label: 'Active schedules', value: loadFailed ? '–' : activeSchedules, sublabel: 'Automated recurring runs', icon: <Calendar />, tone: 'warning' },
            { label: 'Completed runs', value: loadFailed ? '–' : completedRunsCount, sublabel: 'Available for optimisation', icon: <Sparkles />, tone: 'violet' },
          ]}
        />
      </div>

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

      <section className="overflow-hidden rounded-xl border border-(--border-default) bg-(--surface-bg) shadow-none">
        {/* Card header: title + count + type segmented tabs + search */}
        <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-(--border-subtle) px-4 py-3">
          <div className="flex flex-wrap items-center gap-3">
            <div className="flex items-center gap-1.5">
              <Text as="h2" size="sm" weight="semibold" className="text-(--text-default)">
                Configurations
              </Text>
              <span className="rounded-[5px] bg-(--surface-subtle) px-1.5 py-0.5 text-[11px] font-medium tabular-nums text-(--text-muted)">
                {loadFailed ? '–' : filteredTasks.length}
              </span>
            </div>
            <ToggleGroup
              type="single"
              size="sm"
              aria-label="Filter by type"
              value={filterType}
              onValueChange={(value) => {
                if (!value) return
                setFilterType(value)
                setTaskPage(1)
              }}
            >
              {TYPE_FILTERS.map((option) => (
                <ToggleGroupItem key={option.id} value={option.id}>
                  {option.label}
                </ToggleGroupItem>
              ))}
            </ToggleGroup>
          </div>

          <div className="relative w-full sm:w-56">
            <Search
              className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-(--text-muted)"
              aria-hidden="true"
            />
            <Input
              type="search"
              value={searchQuery}
              onChange={(event) => {
                setSearchQuery(event.target.value)
                setTaskPage(1)
              }}
              placeholder="Search forecasts…"
              aria-label="Search forecasts"
              inputSize="sm"
              className="pl-8"
            />
          </div>
        </div>

        {/* Tasks Table / Empty state */}
        <div className="p-3.5">
          {loadFailed ? (
            <EmptyState
              variant="dashed"
              size="compact"
              icon={<AlertCircle />}
              title="Forecasts could not be loaded"
              description="Your forecasts are not lost. Reload the page in a moment."
            />
          ) : filteredTasks.length === 0 ? (
            <EmptyState
              variant="dashed"
              size="compact"
              icon={<TrendingUp />}
              title={tasks.length === 0 ? 'No forecast configurations yet' : 'No matching forecasts'}
              description={
                tasks.length === 0
                  ? 'Build your first forecast for demand, PV, market price, or heat. Once run, results can be directly imported into optimisation.'
                  : 'Try another type filter or search term.'
              }
              action={
                tasks.length === 0 ? (
                  <Button asChild size="sm">
                    <NextLink href="/forecasting/new">
                      <Plus aria-hidden="true" />
                      Create forecast
                    </NextLink>
                  </Button>
                ) : undefined
              }
              onReset={
                tasks.length > 0
                  ? () => {
                      setFilterType('all')
                      setSearchQuery('')
                      setTaskPage(1)
                    }
                  : undefined
              }
            />
          ) : (
            <>
              <Table framed className="[&_td]:px-2 [&_td]:py-2.5 [&_th]:px-2 [&_th]:py-2">
                <TableHeader>
                  <TableRow>
                    <TableHead>Forecast</TableHead>
                    <TableHead>Type</TableHead>
                    <TableHead>Data</TableHead>
                    <TableHead>Model</TableHead>
                    <TableHead>Freshness</TableHead>
                    <TableHead>Latest run</TableHead>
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
                        <TableCell className="max-w-[220px]">
                          <Link
                            href={`/forecasting/${task.id}`}
                            animation="none"
                            className="block max-w-[210px] truncate text-xs font-semibold text-(--text-default) hover:underline"
                            title={task.name}
                          >
                            {task.name}
                          </Link>
                          {task.target_column && (
                            <Text as="div" size="xs" tone="muted" truncate className="max-w-[210px] text-[11px]">
                              Target:{' '}
                              <Text as="span" mono className="text-[11px]">
                                {task.target_column}
                              </Text>
                            </Text>
                          )}
                        </TableCell>
                        <TableCell>
                          <Badge variant={task.forecast_type} size="xs">
                            {FORECAST_TYPE_LABELS[task.forecast_type]}
                          </Badge>
                        </TableCell>
                        <TableCell>
                          <div className="flex items-center gap-1.5 text-xs">
                            <Database className="size-3.5 text-(--text-muted)" aria-hidden="true" />
                            <Text as="span" size="xs">{task.dataset_id ? `Dataset #${task.dataset_id}` : 'IoE API'}</Text>
                          </div>
                          <Text as="div" size="xs" tone="muted" className="text-[11px]">
                            {resolution} · {duration}
                          </Text>
                        </TableCell>
                        <TableCell>
                          <Text as="div" size="xs" weight="medium">
                            {modelLabel(task.model_id)}
                          </Text>
                          <Text as="div" size="xs" tone="muted" className="text-[11px]">
                            Primary: {task.primary_metric?.toUpperCase() || 'RMSE'}
                          </Text>
                        </TableCell>
                        <TableCell>
                          {/* Live forecasts are Fresh until their last hour passes; backtests on a past test range have
                              no validity window, so a completed one reads "Backtested", not stale. */}
                          {!task.latest_experiment_id ? (
                            <Badge status="queued" size="xs" dot={false} icon={AlertCircle}>
                              Not run
                            </Badge>
                          ) : task.latest_experiment?.status === 'queued' || task.latest_experiment?.status === 'running' ? (
                            <Badge status="running" size="xs" dot={false} icon={Clock} />
                          ) : task.latest_experiment?.status === 'failed' ? (
                            <Badge status="failed" size="xs" dot={false} icon={AlertCircle} />
                          ) : isFresh ? (
                            <Badge status="fresh" size="xs" dot={false} icon={CheckCircle2} />
                          ) : task.latest_experiment?.valid_through ? (
                            <Badge status="stale" size="xs" dot={false} icon={Clock}>
                              Expired
                            </Badge>
                          ) : (
                            <Badge status="completed" size="xs" dot={false} icon={CheckCircle2}>
                              Backtested
                            </Badge>
                          )}
                        </TableCell>
                        <TableCell className="whitespace-nowrap">
                          {task.latest_experiment_id ? (
                            <Text as="span" size="xs" mono className="tabular-nums">
                              Run #{task.latest_experiment_id}
                            </Text>
                          ) : (
                            <Text as="span" size="xs" tone="muted">
                              Not run
                            </Text>
                          )}
                        </TableCell>
                        <TableCell className="text-right whitespace-nowrap">
                          <div className="flex items-center justify-end gap-0.5">
                            {task.latest_experiment_id ? (
                              <Button asChild variant="ghost" size="icon-sm" className="size-7 rounded-[6px]" title="View results">
                                <NextLink
                                  href={`/forecasting/${task.id}/result/${task.latest_experiment_id}`}
                                  aria-label={`View results for ${task.name}`}
                                >
                                  <Eye className="size-3.5" aria-hidden="true" />
                                </NextLink>
                              </Button>
                            ) : (
                              <Button
                                variant="ghost"
                                size="icon-sm"
                                className="size-7 rounded-[6px]"
                                disabled
                                title="No results yet"
                                aria-label={`No results yet for ${task.name}`}
                              >
                                <Eye className="size-3.5" aria-hidden="true" />
                              </Button>
                            )}
                            <Button
                              variant="ghost"
                              size="icon-sm"
                              className="size-7 rounded-[6px]"
                              loading={runningTaskId === task.id}
                              disabled={!task.dataset_id}
                              onClick={() => handleRunNow(task)}
                              title="Run forecast now"
                              aria-label={`Run ${task.name} now`}
                            >
                              {runningTaskId !== task.id && <Play className="size-3.5 text-(--success-solid)" aria-hidden="true" />}
                            </Button>
                            <Button asChild variant="ghost" size="icon-sm" className="size-7 rounded-[6px]" title="Edit configuration">
                              <NextLink href={`/forecasting/${task.id}`} aria-label={`Edit ${task.name}`}>
                                <Edit2 className="size-3.5" aria-hidden="true" />
                              </NextLink>
                            </Button>
                            <Button
                              variant="ghost"
                              size="icon-sm"
                              className="size-7 rounded-[6px] text-(--text-muted) hover:bg-(--danger-surface) hover:text-(--danger-foreground)"
                              onClick={() => setDeletingTask(task)}
                              title="Delete task"
                              aria-label={`Delete ${task.name}`}
                            >
                              <Trash2 className="size-3.5" aria-hidden="true" />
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
                  className="mt-3 pt-1"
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
      </section>

      {/* Recurrence Schedules Section */}
      {activeSchedules > 0 && (
        <section className="overflow-hidden rounded-xl border border-(--border-default) bg-(--surface-bg) shadow-none">
          <div className="flex items-center justify-between gap-2 border-b border-(--border-subtle) px-4 py-3">
            <div>
              <Text as="h2" size="sm" weight="semibold" className="text-(--text-default)">
                Active forecast schedules
              </Text>
              <Text size="xs" tone="muted">
                Recurring forecasts refresh your predictions automatically before optimisation runs.
              </Text>
            </div>
            <span className="rounded-[5px] bg-(--surface-subtle) px-1.5 py-0.5 text-[11px] font-medium tabular-nums text-(--text-muted)">
              {activeSchedules}
            </span>
          </div>

          <div className="p-3.5">
            <Table framed className="[&_td]:px-3 [&_td]:py-2.5 [&_th]:px-3 [&_th]:py-2">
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
                        <Link href={`/forecasting/${task.id}`} className="text-xs font-medium text-(--text-default)">
                          {task.name}
                        </Link>
                      </TableCell>
                      <TableCell>
                        <Badge variant="outline" size="xs">{cadence}</Badge>
                      </TableCell>
                      <TableCell numeric className="text-left">
                        {sched.firstRunAt ? formatInZone(sched.firstRunAt, sched.timezone) : 'Immediate'}
                      </TableCell>
                      <TableCell>
                        {sched.timezone || 'UTC'}
                      </TableCell>
                      <TableCell className="text-right">
                        <Button asChild variant="ghost" size="icon-sm" className="size-7 rounded-[6px]" title="Edit schedule">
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
                className="mt-3 pt-1"
                page={currentSchedulePage}
                pageCount={schedulePageCount}
                onPageChange={setSchedulePage}
                total={scheduledTasks.length}
                pageSize={PAGE_SIZE}
                itemLabel="schedules"
              />
            )}
          </div>
        </section>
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
