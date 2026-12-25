'use client'

import { useMemo, useState } from 'react'
import { ArrowUpRight, FlaskConical, LayoutGrid, List, Plus } from '@/components/ui/solar-icons'
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  DataPagination,
  EmptyState,
  Link,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  SkeletonCard,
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
  Toolbar,
  ToolbarActions,
  ToolbarFilters,
  ToolbarSearch,
} from '@/components/ui'
import { formatDate, formatDuration, formatPercent } from '@/lib/formatters'

/** One simulation run, normalised from either the environment API or the workspace library API. */
export interface SimulationRecord {
  id: number
  name: string
  buildingName?: string | null
  status: string
  algorithm?: string | null
  pvFactor?: number | null
  bessFactor?: number | null
  horizonHours?: number | null
  /** Fractions 0–1. */
  selfConsumption?: number | null
  selfSufficiency?: number | null
  createdAt: string
  completedAt?: string | null
  viewHref?: string | null
  errorMessage?: string | null
}

export interface SimulationsTableProps {
  simulations: SimulationRecord[]
  loading?: boolean
  emptyTitle?: string
  emptyDescription?: string
  /** Shows the primary "New experiment" action in the toolbar and empty state. */
  onNewSimulation?: () => void
  pageSize?: number
}

type View = 'table' | 'grid'

const STATUS_OPTIONS = ['COMPLETED', 'RUNNING', 'PENDING', 'FAILED'] as const
const STATUS_LABEL: Record<(typeof STATUS_OPTIONS)[number], string> = {
  COMPLETED: 'Completed',
  RUNNING: 'Running',
  PENDING: 'Pending',
  FAILED: 'Failed',
}

function runSeconds(sim: SimulationRecord): number | null {
  if (!sim.completedAt) return null
  const ms = new Date(sim.completedAt).getTime() - new Date(sim.createdAt).getTime()
  return ms >= 0 ? Math.round(ms / 1000) : null
}

function fraction(v: number | null | undefined): string {
  return v == null ? '—' : formatPercent(v * 100, 1)
}

function factor(v: number | null | undefined): string {
  return v == null ? '—' : v.toFixed(2)
}

function ViewLink({ sim }: { sim: SimulationRecord }) {
  if (!sim.viewHref) return null
  return (
    <Button asChild variant="ghost" size="icon-sm">
      <Link href={sim.viewHref} aria-label={`View results for ${sim.name}`}>
        <ArrowUpRight className="size-3.5" aria-hidden="true" />
      </Link>
    </Button>
  )
}

export function SimulationsTable({
  simulations,
  loading = false,
  emptyTitle = 'No experiments yet',
  emptyDescription = 'Run an experiment to evaluate energy system performance.',
  onNewSimulation,
  pageSize = 10,
}: SimulationsTableProps) {
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState<string>('ALL')
  const [algorithm, setAlgorithm] = useState<string>('ALL')
  const [view, setView] = useState<View>('table')
  const [page, setPage] = useState(1)

  const algorithms = useMemo(
    () => [...new Set(simulations.flatMap((s) => (s.algorithm ? [s.algorithm] : [])))].sort(),
    [simulations],
  )
  const hasParameters = simulations.some((s) => s.pvFactor != null || s.bessFactor != null)
  const hasAlgorithms = algorithms.length > 0

  const filtered = useMemo(() => {
    const query = search.trim().toLowerCase()
    return simulations.filter((s) => {
      if (status !== 'ALL' && s.status.toUpperCase() !== status) return false
      if (algorithm !== 'ALL' && s.algorithm !== algorithm) return false
      if (!query) return true
      return [s.name, s.buildingName, s.algorithm].some((text) => text?.toLowerCase().includes(query))
    })
  }, [simulations, search, status, algorithm])

  const pageCount = Math.max(1, Math.ceil(filtered.length / pageSize))
  const currentPage = Math.min(page, pageCount)
  const visible = filtered.slice((currentPage - 1) * pageSize, currentPage * pageSize)

  const newAction = onNewSimulation ? (
    <Button size="sm" onClick={onNewSimulation}>
      <Plus data-icon="inline-start" aria-hidden="true" />
      New experiment
    </Button>
  ) : undefined

  if (!loading && simulations.length === 0) {
    return (
      <EmptyState
        variant="dashed"
        icon={<FlaskConical />}
        title={emptyTitle}
        description={emptyDescription}
        action={newAction}
      />
    )
  }

  return (
    <section aria-label="Experiment runs" className="flex w-full min-w-0 flex-col gap-3">
      <Toolbar aria-label="Experiment filters">
        <ToolbarSearch
          aria-label="Search experiments"
          placeholder="Search experiments"
          value={search}
          onValueChange={(v) => {
            setSearch(v)
            setPage(1)
          }}
        />
        <ToolbarFilters>
          <Select
            value={status}
            onValueChange={(v) => {
              setStatus(v)
              setPage(1)
            }}
          >
            <SelectTrigger className="w-36" aria-label="Filter by status">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="ALL">All statuses</SelectItem>
              {STATUS_OPTIONS.map((s) => (
                <SelectItem key={s} value={s}>{STATUS_LABEL[s]}</SelectItem>
              ))}
            </SelectContent>
          </Select>
          {hasAlgorithms && (
            <Select
              value={algorithm}
              onValueChange={(v) => {
                setAlgorithm(v)
                setPage(1)
              }}
            >
              <SelectTrigger className="w-36" aria-label="Filter by algorithm">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="ALL">All algorithms</SelectItem>
                {algorithms.map((a) => (
                  <SelectItem key={a} value={a}>{a}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          )}
        </ToolbarFilters>
        <ToolbarActions>
          <ToggleGroup
            type="single"
            size="sm"
            value={view}
            onValueChange={(v) => v && setView(v as View)}
            aria-label="View layout"
          >
            <ToggleGroupItem value="table" aria-label="Table view">
              <List aria-hidden="true" />
            </ToggleGroupItem>
            <ToggleGroupItem value="grid" aria-label="Grid view">
              <LayoutGrid aria-hidden="true" />
            </ToggleGroupItem>
          </ToggleGroup>
          {newAction}
        </ToolbarActions>
      </Toolbar>

      {loading ? (
        view === 'table' ? (
          <SkeletonTable rows={5} columns={hasParameters ? 8 : 5} />
        ) : (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
            <SkeletonCard />
            <SkeletonCard />
            <SkeletonCard />
          </div>
        )
      ) : filtered.length === 0 ? (
        <EmptyState
          variant="dashed"
          size="compact"
          icon={<FlaskConical />}
          title="No matching experiments"
          description="Adjust the search or filters."
        />
      ) : view === 'table' ? (
        <Table framed aria-label="Experiments table">
          <TableHeader>
            <TableRow>
              <TableHead>Experiment</TableHead>
              <TableHead>Status</TableHead>
              {hasAlgorithms && <TableHead>Algorithm</TableHead>}
              {hasParameters && (
                <>
                  <TableHead numeric>PV factor</TableHead>
                  <TableHead numeric>Battery factor</TableHead>
                  <TableHead numeric>Horizon</TableHead>
                  <TableHead numeric>Self-cons.</TableHead>
                  <TableHead numeric>Self-suff.</TableHead>
                </>
              )}
              <TableHead>Created</TableHead>
              {!hasParameters && <TableHead numeric>Duration</TableHead>}
              <TableHead className="w-12">
                <Text as="span" className="sr-only">Actions</Text>
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {visible.map((sim) => (
              <TableRow key={sim.id}>
                <TableCell className="max-w-72">
                  <Text size="sm" weight="medium" truncate>{sim.name}</Text>
                  {sim.buildingName && <Text size="xs" tone="muted" truncate>{sim.buildingName}</Text>}
                  {sim.errorMessage && (
                    <Text size="xs" tone="danger" truncate title={sim.errorMessage}>
                      {sim.errorMessage}
                    </Text>
                  )}
                </TableCell>
                <TableCell>
                  <Badge status={sim.status} size="sm" />
                </TableCell>
                {hasAlgorithms && (
                  <TableCell>
                    <Text mono size="sm" tone="soft">{sim.algorithm ?? '—'}</Text>
                  </TableCell>
                )}
                {hasParameters && (
                  <>
                    <TableCell numeric>{factor(sim.pvFactor)}</TableCell>
                    <TableCell numeric>{factor(sim.bessFactor)}</TableCell>
                    <TableCell numeric>{sim.horizonHours != null ? `${sim.horizonHours} h` : '—'}</TableCell>
                    <TableCell numeric>{fraction(sim.selfConsumption)}</TableCell>
                    <TableCell numeric>{fraction(sim.selfSufficiency)}</TableCell>
                  </>
                )}
                <TableCell numeric className="text-left">{formatDate(sim.createdAt)}</TableCell>
                {!hasParameters && <TableCell numeric>{formatDuration(runSeconds(sim))}</TableCell>}
                <TableCell>
                  <ViewLink sim={sim} />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      ) : (
        <div role="list" aria-label="Experiments cards" className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
          {visible.map((sim) => (
            <Card key={sim.id} as="article" role="listitem">
              <CardHeader action={<Badge status={sim.status} size="sm" />}>
                <CardTitle className="truncate">{sim.name}</CardTitle>
                <Text mono size="xs" tone="muted">
                  {[sim.buildingName, sim.algorithm, formatDate(sim.createdAt)].filter(Boolean).join(' · ')}
                </Text>
              </CardHeader>
              <CardContent className="flex flex-col gap-3">
                {hasParameters ? (
                  <div className="grid grid-cols-2 gap-x-4 gap-y-2">
                    <Text size="xs" tone="muted">PV / battery</Text>
                    <Text mono size="sm" className="text-right">
                      {factor(sim.pvFactor)} / {factor(sim.bessFactor)}
                    </Text>
                    <Text size="xs" tone="muted">Self-consumption</Text>
                    <Text mono size="sm" className="text-right">{fraction(sim.selfConsumption)}</Text>
                    <Text size="xs" tone="muted">Self-sufficiency</Text>
                    <Text mono size="sm" className="text-right">{fraction(sim.selfSufficiency)}</Text>
                  </div>
                ) : (
                  <div className="grid grid-cols-2 gap-x-4">
                    <Text size="xs" tone="muted">Duration</Text>
                    <Text mono size="sm" className="text-right">{formatDuration(runSeconds(sim))}</Text>
                  </div>
                )}
                {sim.errorMessage && (
                  <Text size="xs" tone="danger" leading="relaxed">{sim.errorMessage}</Text>
                )}
                {sim.viewHref && (
                  <div className="flex justify-end">
                    <Link href={sim.viewHref} size="sm">View results</Link>
                  </div>
                )}
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      {!loading && filtered.length > 0 && (
        <DataPagination
          page={currentPage}
          pageCount={pageCount}
          onPageChange={setPage}
          total={filtered.length}
          pageSize={pageSize}
          itemLabel="experiment runs"
        />
      )}
    </section>
  )
}
