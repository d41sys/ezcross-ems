'use client'

/**
 * Optimization — Screen A: runs overview.
 * PageHeader with the primary action, a KPI stat row, then the framed runs
 * table (5 rows per page) with row actions. Only optimisation runs are listed —
 * forecasting has its own feature. The leading checkbox column selects
 * completed runs for comparison; the selection banner below links to compare.
 */

import { useRouter } from 'next/navigation'
import { useState } from 'react'
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion'
import { AlertCircle, CheckCircle2, Edit2, Eye, Loader, MapPin, Plus, RefreshCw, Search, Trash2, X, Zap } from '@/components/ui/solar-icons'

import {
  Alert,
  Badge,
  Button,
  Checkbox,
  ConfirmDialog,
  DataPagination,
  EmptyState,
  Input,
  Link,
  PageHeader,
  Separator,
  SkeletonTable,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
  ToggleGroup,
  ToggleGroupItem,
  toast,
} from '@/components/ui'
import { deleteExperiment } from '@/lib/api/experiments'
import { useExperimentsV2 } from '../store'
import { useDemoRuns, type DemoRun } from '../shared/useDemoData'

/** Rows per table page. */
const RUNS_PAGE_SIZE = 5

type StatusFilter = 'all' | 'completed' | 'running' | 'failed'

export function ExperimentsList({ token }: { token: string }) {
  const router = useRouter()
  const reduceMotion = useReducedMotion()
  const compareSel = useExperimentsV2((s) => s.compareSel)
  const toggleCompare = useExperimentsV2((s) => s.toggleCompare)
  const setCompareSel = useExperimentsV2((s) => s.setCompareSel)
  const { runs, loading, error, reload } = useDemoRuns(token)

  const [page, setPage] = useState(1)
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all')
  const [searchQuery, setSearchQuery] = useState('')
  const [runToDelete, setRunToDelete] = useState<DemoRun | null>(null)
  const [isDeleting, setIsDeleting] = useState(false)
  // Nothing loaded is not the same as nothing there: the counts and "No optimization runs yet" stay out.
  const loadFailed = Boolean(error) && runs.length === 0
  const known = !loading && !loadFailed

  const completed = runs.filter((r) => r.status === 'completed')
  const inProgressCount = runs.filter((r) => r.status === 'running' || r.status === 'queued').length
  const failedCount = runs.filter((r) => r.status === 'failed').length

  const needle = searchQuery.trim().toLowerCase()
  const filteredRuns = runs.filter((r) => {
    if (statusFilter === 'completed' && r.status !== 'completed') return false
    if (statusFilter === 'running' && r.status !== 'running' && r.status !== 'queued') return false
    if (statusFilter === 'failed' && r.status !== 'failed') return false
    if (!needle) return true
    return (
      r.name.toLowerCase().includes(needle) ||
      r.expId.toLowerCase().includes(needle) ||
      r.experiment.environmentName.toLowerCase().includes(needle) ||
      r.experiment.engineName.toLowerCase().includes(needle)
    )
  })

  const pageCount = Math.max(1, Math.ceil(filteredRuns.length / RUNS_PAGE_SIZE))
  const currentPage = Math.min(page, pageCount)
  const pageRuns = filteredRuns.slice((currentPage - 1) * RUNS_PAGE_SIZE, currentPage * RUNS_PAGE_SIZE)
  const pageCompleted = pageRuns.filter((r) => r.status === 'completed')

  // Keep compare selection valid if runs list updates
  const validSel = compareSel.filter((id) => completed.some((r) => r.id === id))
  if (validSel.length !== compareSel.length && compareSel.length > 0) {
    queueMicrotask(() => setCompareSel(validSel))
  }

  const allPageSelected = pageCompleted.length > 0 && pageCompleted.every((r) => compareSel.includes(r.id))
  const somePageSelected = pageCompleted.some((r) => compareSel.includes(r.id)) && !allPageSelected

  const handleToggleSelectAll = () => {
    const pageIds = pageCompleted.map((r) => r.id)
    if (allPageSelected || somePageSelected) {
      setCompareSel(compareSel.filter((id) => !pageIds.includes(id)))
    } else {
      setCompareSel([...compareSel, ...pageIds.filter((id) => !compareSel.includes(id))])
    }
  }

  const handleConfirmDelete = async () => {
    if (!runToDelete) return
    setIsDeleting(true)
    try {
      await deleteExperiment(runToDelete.id, token)
      toast.success(`Optimization run EXP-${runToDelete.id} deleted`)
      setRunToDelete(null)
      reload()
    } catch {
      toast.error('Failed to delete optimization run')
    } finally {
      setIsDeleting(false)
    }
  }

  const newRunAction = (
    <Button asChild size="sm">
      <Link href="/optimization/new" animation="none">
        <Plus aria-hidden="true" />
        New run
      </Link>
    </Button>
  )

  return (
    <div className="look-grid min-h-full bg-(--surface-canvas) p-2.5">
      <div className="flex w-full flex-col gap-3">
        <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) px-4 py-3.5 shadow-none">
          <PageHeader
            size="sm"
            title="Optimization"
            description="Optimisation runs on your workspace environments. Select two or more completed runs to compare."
            actions={newRunAction}
            stats={[
              { label: 'Total runs', value: known ? runs.length : '–', sublabel: 'In this workspace', icon: <Zap />, tone: 'blue' },
              { label: 'Completed', value: known ? completed.length : '–', sublabel: 'Available to compare', icon: <CheckCircle2 />, tone: 'success' },
              { label: 'In progress', value: known ? inProgressCount : '–', sublabel: 'Queued or running', icon: <Loader />, tone: 'warning' },
              { label: 'Failed', value: known ? failedCount : '–', sublabel: 'Edit and rerun to retry', icon: <AlertCircle />, tone: 'danger' },
            ]}
          />
        </div>

        {error && <Alert size="compact" variant="danger" description={error} />}

        <section className="overflow-hidden rounded-xl border border-(--border-default) bg-(--surface-bg) shadow-none">
          <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-(--border-subtle) px-4 py-3">
            <div className="flex flex-wrap items-center gap-3">
              <div className="flex items-center gap-1.5">
                <Text as="h2" size="sm" weight="semibold" className="text-(--text-default)">
                  Runs
                </Text>
                <span className="rounded-[5px] bg-(--surface-subtle) px-1.5 py-0.5 text-[11px] font-medium tabular-nums text-(--text-muted)">
                  {loadFailed ? '–' : filteredRuns.length}
                </span>
              </div>
              <ToggleGroup
                type="single"
                size="sm"
                aria-label="Filter runs by status"
                value={statusFilter}
                onValueChange={(value) => {
                  if (!value) return
                  setStatusFilter(value as StatusFilter)
                  setPage(1)
                }}
              >
                <ToggleGroupItem value="all">All</ToggleGroupItem>
                <ToggleGroupItem value="completed">Completed</ToggleGroupItem>
                <ToggleGroupItem value="running">In progress</ToggleGroupItem>
                <ToggleGroupItem value="failed">Failed</ToggleGroupItem>
              </ToggleGroup>
            </div>

            <div className="flex items-center gap-1.5">
              <div className="relative w-48 sm:w-56">
                <Search
                  className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-(--text-muted)"
                  aria-hidden="true"
                />
                <Input
                  type="search"
                  value={searchQuery}
                  onChange={(event) => {
                    setSearchQuery(event.target.value)
                    setPage(1)
                  }}
                  placeholder="Search runs…"
                  aria-label="Search optimization runs"
                  inputSize="sm"
              className="pl-8"
                />
              </div>
              <Button
                variant="outline"
                size="icon-sm"
                className="border-(--border-default) bg-(--surface-bg) text-(--text-muted) hover:text-(--text-default)"
                aria-label="Refresh list"
                title="Refresh list"
                onClick={reload}
              >
                <RefreshCw className="size-3.5" aria-hidden="true" />
              </Button>
            </div>
          </div>

          <div className="p-3.5">
            {loading ? (
              <div aria-busy="true" aria-label="Loading optimization runs">
                <SkeletonTable rows={RUNS_PAGE_SIZE} columns={6} />
              </div>
            ) : loadFailed ? (
              <EmptyState
                variant="dashed"
                size="compact"
                icon={<AlertCircle />}
                title="Runs could not be loaded"
                description="Your runs are not lost. Try again in a moment."
                action={<Button type="button" size="sm" variant="outline" onClick={reload}>Try again</Button>}
              />
            ) : filteredRuns.length === 0 ? (
              <EmptyState
                variant="dashed"
                size="compact"
                icon={<Zap />}
                title={runs.length === 0 ? 'No optimization runs yet' : 'No matching runs'}
                description={
                  runs.length === 0
                    ? 'Configure a run on one of your environments and it will show up here.'
                    : 'Try another status filter or search term.'
                }
                action={runs.length === 0 ? newRunAction : undefined}
                onReset={
                  runs.length > 0
                    ? () => {
                        setStatusFilter('all')
                        setSearchQuery('')
                        setPage(1)
                      }
                    : undefined
                }
              />
            ) : (
              <>
                <Table framed className="[&_td]:px-3 [&_td]:py-2.5 [&_th]:px-3 [&_th]:py-2">
                  <TableHeader>
                    <TableRow>
                      <TableHead className="w-10">
                        <Checkbox
                          checked={allPageSelected ? true : somePageSelected ? 'indeterminate' : false}
                          disabled={pageCompleted.length === 0}
                          onCheckedChange={handleToggleSelectAll}
                          aria-label="Toggle select all completed runs"
                        />
                      </TableHead>
                      <TableHead>Run</TableHead>
                      <TableHead>Environment &amp; engine</TableHead>
                      <TableHead>Headline KPI</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead className="text-right">Actions</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {pageRuns.map((run) => (
                      <ListRow
                        key={run.id}
                        run={run}
                        checked={compareSel.includes(run.id)}
                        onToggle={() => toggleCompare(run.id)}
                        onEdit={() => router.push(`/optimization/new?clone=${run.id}`)}
                        onView={() => router.push(`/optimization/run/${run.id}`)}
                        onDelete={() => setRunToDelete(run)}
                      />
                    ))}
                  </TableBody>
                </Table>

                {filteredRuns.length > RUNS_PAGE_SIZE && (
                  <DataPagination
                    className="mt-3 pt-1"
                    page={currentPage}
                    pageCount={pageCount}
                    onPageChange={setPage}
                    total={filteredRuns.length}
                    pageSize={RUNS_PAGE_SIZE}
                    itemLabel="runs"
                  />
                )}
              </>
            )}

            {/* Selection banner — stays strictly BELOW the table */}
            <AnimatePresence initial={false}>
              {compareSel.length > 0 && (
                <motion.div
                  key="compare-selection-bar"
                  initial={reduceMotion ? false : { opacity: 0, y: 6 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={reduceMotion ? { opacity: 0 } : { opacity: 0, y: 4 }}
                  transition={reduceMotion ? { duration: 0 } : { duration: 0.16, ease: [0.22, 1, 0.36, 1] }}
                  className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-(--interactive-selected-border) bg-(--interactive-selected-bg) px-3.5 py-2.5"
                >
                  <div className="flex items-center gap-2.5">
                    <Text as="span" size="xs" weight="semibold" className="whitespace-nowrap text-(--accent-text)">
                      <Text as="span" mono>{compareSel.length}</Text> {compareSel.length === 1 ? 'run' : 'runs'} selected
                    </Text>
                    <Separator orientation="vertical" className="h-4" />
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      className="h-7 gap-1 rounded-[6px] px-2 text-xs"
                      onClick={() => setCompareSel([])}
                    >
                      <X className="size-3.5" aria-hidden="true" />
                      Deselect all
                    </Button>
                  </div>

                  {compareSel.length >= 2 ? (
                    <Button asChild size="sm">
                      <Link href="/optimization/compare" animation="none">
                        Compare selected ({compareSel.length}) →
                      </Link>
                    </Button>
                  ) : (
                    <Text as="span" size="xs" tone="soft">
                      Select at least 2 completed runs to compare
                    </Text>
                  )}
                </motion.div>
              )}
            </AnimatePresence>
          </div>
        </section>

        <ConfirmDialog
          open={runToDelete !== null}
          onOpenChange={(open) => !open && setRunToDelete(null)}
          title="Delete optimization run"
          itemName={runToDelete ? `${runToDelete.name} (EXP-${runToDelete.id})` : ''}
          itemKind="Optimization run"
          description="Are you sure you want to delete this optimization run? All associated telemetry and results will be permanently removed."
          confirmLabel="Delete run"
          confirmLoading={isDeleting}
          onConfirm={handleConfirmDelete}
        />
      </div>
    </div>
  )
}

function ListRow({
  run,
  checked,
  onToggle,
  onEdit,
  onView,
  onDelete,
}: {
  run: DemoRun
  checked: boolean
  onToggle: () => void
  onEdit: () => void
  onView: () => void
  onDelete: () => void
}) {
  const completed = run.status === 'completed'

  return (
    <TableRow>
      <TableCell>
        <Checkbox
          checked={completed && checked}
          disabled={!completed}
          onCheckedChange={onToggle}
          aria-label={completed ? `Select ${run.name} for comparison` : `${run.name} can be compared once completed`}
        />
      </TableCell>

      <TableCell>
        <Link href={`/optimization/run/${run.id}`} className="text-xs font-semibold text-(--text-default)">
          {run.name}
        </Link>
        <Text as="div" size="xs" tone="muted" mono className="text-[11px]">
          {run.expId}
        </Text>
      </TableCell>

      <TableCell>
        <div className="flex items-center gap-1.5 text-xs">
          <MapPin className="size-3.5 text-(--text-muted)" aria-hidden="true" />
          <Text as="span" size="xs" className="whitespace-nowrap">{run.experiment.environmentName}</Text>
        </div>
        <Text as="div" size="xs" tone="muted" mono className="text-[11px]">
          {run.experiment.engineName} · {run.duration}
        </Text>
      </TableCell>

      <TableCell>
        <Text as="div" size="xs" weight="semibold" mono className="tabular-nums">
          {run.kpi}
        </Text>
        <Text as="div" size="xs" tone="muted" className="text-[11px]">
          {run.kpiLabel}
        </Text>
      </TableCell>

      <TableCell>
        <Badge status={run.status} size="xs" />
        <Text as="div" size="xs" tone="muted" mono className="mt-1 whitespace-nowrap text-[11px]">
          {run.when}
        </Text>
      </TableCell>

      <TableCell className="text-right">
        <div className="flex items-center justify-end gap-0.5">
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            className="size-7 rounded-[6px]"
            title="View results"
            aria-label={`View results for ${run.name}`}
            onClick={onView}
          >
            <Eye className="size-3.5" aria-hidden="true" />
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            className="size-7 rounded-[6px]"
            title="Edit and rerun"
            aria-label={`Edit and rerun configuration for ${run.name}`}
            onClick={onEdit}
          >
            <Edit2 className="size-3.5" aria-hidden="true" />
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            className="size-7 rounded-[6px] text-(--text-muted) hover:bg-(--danger-surface) hover:text-(--danger-foreground)"
            title="Delete run"
            aria-label={`Delete optimization run ${run.name}`}
            onClick={onDelete}
          >
            <Trash2 className="size-3.5" aria-hidden="true" />
          </Button>
        </div>
      </TableCell>
    </TableRow>
  )
}
