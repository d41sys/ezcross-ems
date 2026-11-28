'use client'

import { useMemo, useState } from 'react'
import { FlaskConical, List, LayoutGrid } from 'lucide-react'
import { ExperimentCard } from './experiment-card'
import {
  DataPagination,
  EmptyState,
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Table,
  TableBody,
  TableHead,
  TableHeader,
  TableRow,
  ToggleGroup,
  ToggleGroupItem,
  Toolbar,
  ToolbarActions,
  ToolbarActiveFilters,
  ToolbarFilters,
  ToolbarSearch,
} from '@/components/ui'
import { SlidingHighlight } from '@/components/ui/internal/sliding-highlight'
import type { Experiment, ServiceType } from '@/lib/api/experiments'

type FilterValue = 'all' | ServiceType | 'running' | 'failed'
type SortValue = 'newest' | 'oldest' | 'name-asc' | 'name-desc'
type RecordsView = 'table' | 'cards'

const PAGE_SIZE = 7

const FILTER_OPTIONS: { value: FilterValue; label: string }[] = [
  { value: 'all', label: 'All experiments' },
  { value: 'forecasting', label: 'Forecasting' },
  { value: 'optimisation', label: 'Optimisation' },
  { value: 'running', label: 'Running' },
  { value: 'failed', label: 'Failed' },
]

const SORT_OPTIONS: { value: SortValue; label: string }[] = [
  { value: 'newest', label: 'Newest first' },
  { value: 'oldest', label: 'Oldest first' },
  { value: 'name-asc', label: 'Name: A–Z' },
  { value: 'name-desc', label: 'Name: Z–A' },
]

interface ExperimentListProps {
  experiments: Experiment[]
  onOpen: (id: number) => void
  onEdit: (experiment: Experiment) => void
  onDelete: (id: number) => void
  onDuplicate?: (id: number) => void
}

function sortExperiments(list: Experiment[], sort: SortValue): Experiment[] {
  const sorted = [...list]
  switch (sort) {
    case 'newest':
      return sorted.sort((a, b) => +new Date(b.createdAt) - +new Date(a.createdAt))
    case 'oldest':
      return sorted.sort((a, b) => +new Date(a.createdAt) - +new Date(b.createdAt))
    case 'name-asc':
      return sorted.sort((a, b) => a.name.localeCompare(b.name))
    case 'name-desc':
      return sorted.sort((a, b) => b.name.localeCompare(a.name))
  }
}

export function ExperimentList({ experiments, onOpen, onEdit, onDelete, onDuplicate }: ExperimentListProps) {
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState<FilterValue>('all')
  const [sort, setSort] = useState<SortValue>('newest')
  const [view, setView] = useState<RecordsView>('table')
  const [page, setPage] = useState(1)

  const filtered = useMemo(() => {
    const query = search.trim().toLowerCase()
    const matches = experiments.filter((e) => {
      if (filter === 'running' && !(e.status === 'running' || e.status === 'queued')) return false
      if (filter === 'failed' && e.status !== 'failed') return false
      if (filter !== 'all' && filter !== 'running' && filter !== 'failed' && e.service !== filter) return false
      if (query && !e.name.toLowerCase().includes(query)) return false
      return true
    })
    return sortExperiments(matches, sort)
  }, [experiments, search, filter, sort])

  const pageCount = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE))
  const effectivePage = Math.min(page, pageCount)
  const paginated = filtered.slice((effectivePage - 1) * PAGE_SIZE, effectivePage * PAGE_SIZE)

  return (
    <section aria-label="Experiment records" className="flex w-full min-w-0 flex-col gap-3">
      <Toolbar aria-label="Experiment filters">
        <ToolbarSearch
          aria-label="Search experiments"
          placeholder="Search experiments"
          value={search}
          onValueChange={(v) => { setSearch(v); setPage(1) }}
        />
        <ToolbarFilters>
          <Select value={filter} onValueChange={(v) => { setFilter(v as FilterValue); setPage(1) }}>
            <SelectTrigger aria-label="Filter experiments" className="h-9 w-40">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectGroup>
                {FILTER_OPTIONS.map((o) => (
                  <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>
                ))}
              </SelectGroup>
            </SelectContent>
          </Select>
          <Select value={sort} onValueChange={(v) => setSort(v as SortValue)}>
            <SelectTrigger aria-label="Sort experiments" className="h-9 w-40">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectGroup>
                {SORT_OPTIONS.map((o) => (
                  <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>
                ))}
              </SelectGroup>
            </SelectContent>
          </Select>
        </ToolbarFilters>
        <ToolbarActions>
          <ToggleGroup type="single" size="sm" value={view} onValueChange={(v) => setView(v as RecordsView)} aria-label="Records view">
            <ToggleGroupItem value="table" aria-label="Table view"><List /></ToggleGroupItem>
            <ToggleGroupItem value="cards" aria-label="Card view"><LayoutGrid /></ToggleGroupItem>
          </ToggleGroup>
        </ToolbarActions>
      </Toolbar>
      <ToolbarActiveFilters
        filters={[
          ...(search.trim() ? [{ key: 'search', label: `“${search.trim()}”`, onRemove: () => setSearch('') }] : []),
          ...(filter !== 'all'
            ? [{ key: 'filter', label: FILTER_OPTIONS.find((o) => o.value === filter)?.label ?? filter, onRemove: () => setFilter('all') }]
            : []),
        ]}
        onClearAll={() => { setSearch(''); setFilter('all'); setPage(1) }}
      />

      {filtered.length === 0 ? (
        <EmptyState
          icon={<FlaskConical />}
          title={experiments.length > 0 ? 'No matching experiments' : 'No experiments yet'}
          description={
            experiments.length > 0
              ? 'Change the filter or search to see more experiment runs.'
              : 'Use New Experiment to run forecasting or optimisation models.'
          }
          onReset={
            experiments.length > 0 && (search !== '' || filter !== 'all' || sort !== 'newest')
              ? () => { setSearch(''); setFilter('all'); setSort('newest'); setPage(1) }
              : undefined
          }
        />
      ) : view === 'table' ? (
        <Table framed>
            <TableHeader>
              <TableRow>
                <TableHead>Experiment</TableHead>
                <TableHead className="hidden sm:table-cell">Service</TableHead>
                <TableHead className="hidden sm:table-cell">Status</TableHead>
                <TableHead className="text-right">Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {paginated.map((e) => (
                <ExperimentCard
                  key={e.id}
                  experiment={e}
                  onOpen={onOpen}
                  onEdit={onEdit}
                  onDelete={onDelete}
                  onDuplicate={onDuplicate}
                  variant="table-row"
                />
              ))}
            </TableBody>
          </Table>
      ) : (
        <div className="relative isolate">
          <SlidingHighlight items="[data-slot=card]" className="rounded-[var(--radius-lg)] bg-(--surface-hover)" />
          <ul aria-label="Experiment list" className="grid min-w-0 grid-cols-1 gap-2 sm:grid-cols-2">
            {paginated.map((e) => (
              <li key={e.id}>
                <ExperimentCard
                  experiment={e}
                  onOpen={onOpen}
                  onEdit={onEdit}
                  onDelete={onDelete}
                  onDuplicate={onDuplicate}
                />
              </li>
            ))}
          </ul>
        </div>
      )}

      <DataPagination
        page={effectivePage}
        pageCount={pageCount}
        onPageChange={setPage}
        total={filtered.length}
        pageSize={PAGE_SIZE}
        itemLabel="experiments"
      />
    </section>
  )
}
