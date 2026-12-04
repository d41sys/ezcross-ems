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
import { AlertCircle, CheckCircle2, Edit2, Eye, Loader, MapPin, Plus, RefreshCw, Trash2, X, Zap } from '@/components/ui/solar-icons'

import {
  Alert,
  Badge,
  Button,
  Checkbox,
  ConfirmDialog,
  DataPagination,
  EmptyState,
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
  toast,
} from '@/components/ui'
import { DashboardPageShell } from '@/components/layout'
import { deleteExperiment } from '@/lib/api/experiments'
import { useExperimentsV2 } from '../store'
import { useDemoRuns, type DemoRun } from '../shared/useDemoData'

/** Rows per table page. */
const RUNS_PAGE_SIZE = 5

export function ExperimentsList({ token }: { token: string }) {
  const router = useRouter()
  const compareSel = useExperimentsV2((s) => s.compareSel)
  const toggleCompare = useExperimentsV2((s) => s.toggleCompare)
  const setCompareSel = useExperimentsV2((s) => s.setCompareSel)
  const { runs, loading, error, reload } = useDemoRuns(token)

  const [page, setPage] = useState(1)
  const [runToDelete, setRunToDelete] = useState<DemoRun | null>(null)
  const [isDeleting, setIsDeleting] = useState(false)

  const completed = runs.filter((r) => r.status === 'completed')
  const inProgressCount = runs.filter((r) => r.status === 'running' || r.status === 'queued').length
  const failedCount = runs.filter((r) => r.status === 'failed').length

  const pageCount = Math.max(1, Math.ceil(runs.length / RUNS_PAGE_SIZE))
  const currentPage = Math.min(page, pageCount)
  const pageRuns = runs.slice((currentPage - 1) * RUNS_PAGE_SIZE, currentPage * RUNS_PAGE_SIZE)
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
        <Plus className="size-4" aria-hidden="true" />
        New run
      </Link>
    </Button>
  )

  return (
    <DashboardPageShell>
      <PageHeader
        title="Optimization"
        description="Optimisation runs on your workspace environments. Select two or more completed runs to compare."
        actions={newRunAction}
        stats={[
          { label: 'Total runs', value: loading ? '–' : runs.length, sublabel: 'In this workspace', icon: <Zap />, tone: 'blue' },
          { label: 'Completed', value: loading ? '–' : completed.length, sublabel: 'Available to compare', icon: <CheckCircle2 />, tone: 'success' },
          { label: 'In progress', value: loading ? '–' : inProgressCount, sublabel: 'Queued or running', icon: <Loader />, tone: 'warning' },
          { label: 'Failed', value: loading ? '–' : failedCount, sublabel: 'Edit and rerun to retry', icon: <AlertCircle />, tone: 'danger' },
        ]}
      />

      {error && <Alert size="compact" variant="danger" description={error} />}

      {loading ? (
        <div className="flex flex-col gap-6" aria-busy="true" aria-label="Loading optimization runs">
          <SkeletonTable rows={RUNS_PAGE_SIZE} columns={6} />
        </div>
      ) : (
        <>
          <div className="flex flex-col gap-4">
            <div className="flex h-9 items-center justify-between gap-3">
              <div className="flex items-center gap-2">
                <Text as="h2" size="base" weight="semibold" leading="snug">
                  Runs
                </Text>
                <Badge size="sm" variant="neutral" mono>{runs.length}</Badge>
              </div>
              <Button variant="ghost" size="icon-sm" aria-label="Refresh list" title="Refresh list" onClick={reload}>
                <RefreshCw className="size-3.5" aria-hidden="true" />
              </Button>
            </div>

            {runs.length === 0 ? (
              <EmptyState
                variant="dashed"
                icon={<Zap />}
                title="No optimization runs yet"
                description="Configure a run on one of your environments and it will show up here."
                action={newRunAction}
              />
            ) : (
              <>
                <Table framed>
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
                      <TableHead>Environment & engine</TableHead>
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

                {runs.length > RUNS_PAGE_SIZE && (
                  <DataPagination
                    page={currentPage}
                    pageCount={pageCount}
                    onPageChange={setPage}
                    total={runs.length}
                    pageSize={RUNS_PAGE_SIZE}
                    itemLabel="runs"
                  />
                )}
              </>
            )}

            {/* Selection banner — stays strictly BELOW the table */}
            {compareSel.length > 0 && (
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-(--border-default) bg-(--surface-default) px-4 py-3">
                <div className="flex items-center gap-3">
                  <Text as="span" size="sm" weight="semibold" tone="default" className="whitespace-nowrap">
                    <Text as="span" mono>{compareSel.length}</Text> {compareSel.length === 1 ? 'run' : 'runs'} selected
                  </Text>
                  <Separator orientation="vertical" className="h-4" />
                  <Button type="button" variant="ghost" size="sm" onClick={() => setCompareSel([])}>
                    <X aria-hidden="true" />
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
              </div>
            )}
          </div>
        </>
      )}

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
    </DashboardPageShell>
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
        <Link href={`/optimization/run/${run.id}`} className="text-xs font-medium text-(--text-default)">
          {run.name}
        </Link>
        <Text as="div" size="xs" tone="muted" mono>
          {run.expId}
        </Text>
      </TableCell>

      <TableCell>
        <div className="flex items-center gap-1.5">
          <MapPin className="size-3.5 text-(--text-muted)" aria-hidden="true" />
          <Text as="span" className="whitespace-nowrap">{run.experiment.environmentName}</Text>
        </div>
        <Text as="div" size="xs" tone="muted" mono>
          {run.experiment.engineName} · {run.duration}
        </Text>
      </TableCell>

      <TableCell>
        <Text as="div" weight="medium" mono>
          {run.kpi}
        </Text>
        <Text as="div" className="text-eyebrow-sm text-(--text-muted)">
          {run.kpiLabel}
        </Text>
      </TableCell>

      <TableCell>
        <Badge status={run.status} size="sm" />
        <Text as="div" size="xs" tone="muted" mono className="mt-1 whitespace-nowrap">
          {run.when}
        </Text>
      </TableCell>

      <TableCell className="text-right">
        <div className="flex items-center justify-end gap-1.5">
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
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
            title="Delete run"
            aria-label={`Delete optimization run ${run.name}`}
            onClick={onDelete}
          >
            <Trash2 className="size-3.5 text-(--danger-solid)" aria-hidden="true" />
          </Button>
        </div>
      </TableCell>
    </TableRow>
  )
}
