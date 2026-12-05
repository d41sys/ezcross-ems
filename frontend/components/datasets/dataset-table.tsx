'use client'

import { useMemo, useState, type ReactNode } from 'react'
import {
  Database,
  Download,
  Eye,
  FileText,
  LayoutGrid,
  Rows3,
  Trash2,
} from '@/components/ui/solar-icons'
import {
  Badge,
  Button,
  Card,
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
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
  ToggleGroup,
  ToggleGroupItem,
  Toolbar,
  ToolbarActions,
  ToolbarActiveFilters,
  ToolbarFilters,
  ToolbarSearch,
  type BadgeVariant,
} from '@/components/ui'
import { cn, formatBytes } from '@/lib/utils'
import { formatDate, formatNumber } from '@/lib/formatters'
import type { Dataset, DatasetCategory } from '@/lib/api/datasets'

export interface DatasetTableProps {
  datasets: Dataset[]
  onEdit: (id: number) => void
  onDelete: (id: number) => void
  /** Omit to hide the download action (e.g. sources without a download endpoint). */
  onDownload?: (id: number) => void
  /** Primary action (e.g. upload), shown right of the view toggle and in the empty state. */
  action?: ReactNode
}

type SortValue = 'newest' | 'oldest' | 'name-asc' | 'name-desc' | 'rows-desc'
type RecordsView = 'table' | 'grid'

const PAGE_SIZE = 8

const ALL_CATEGORIES: (DatasetCategory | 'ALL')[] = [
  'ALL',
  'DEMAND',
  'PV',
  'WEATHER',
  'TARIFF',
  'OTHER',
]

const CATEGORY_LABEL: Record<DatasetCategory | 'ALL', string> = {
  ALL: 'All categories',
  DEMAND: 'Demand',
  PV: 'PV generation',
  WEATHER: 'Weather',
  TARIFF: 'Tariff',
  OTHER: 'Other',
}

const SORT_OPTIONS: { value: SortValue; label: string }[] = [
  { value: 'newest', label: 'Newest first' },
  { value: 'oldest', label: 'Oldest first' },
  { value: 'name-asc', label: 'Name (A–Z)' },
  { value: 'name-desc', label: 'Name (Z–A)' },
  { value: 'rows-desc', label: 'Most rows' },
]

const CATEGORY_BADGE: Record<DatasetCategory, BadgeVariant> = {
  DEMAND: 'brand',
  PV: 'warning',
  WEATHER: 'info',
  TARIFF: 'success',
  OTHER: 'neutral',
}

/** Short day-precision label; falls back to the raw value when it isn't a parseable date. */
function shortDate(raw: string): string {
  const formatted = formatDate(raw.replace(' ', 'T'))
  return formatted === '—' ? raw : formatted
}

function dateRangeOf(ds: Dataset): string | null {
  const { first_date, last_date } = ds.metadata_ ?? {}
  if (first_date && last_date) return `${shortDate(first_date)} → ${shortDate(last_date)}`
  return first_date ? shortDate(first_date) : null
}

function RowActions({
  dataset,
  onEdit,
  onDelete,
  onDownload,
  className,
}: Pick<DatasetTableProps, 'onEdit' | 'onDelete' | 'onDownload'> & {
  dataset: Dataset
  className?: string
}) {
  return (
    <div className={cn('flex shrink-0 items-center gap-1', className)}>
      <Button
        type="button"
        variant="ghost"
        size="icon-sm"
        aria-label={`Preview ${dataset.name}`}
        onClick={() => onEdit(dataset.id)}
      >
        <Eye className="size-3.5" aria-hidden="true" />
      </Button>
      {onDownload && (
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          aria-label={`Download ${dataset.name}`}
          onClick={() => onDownload(dataset.id)}
        >
          <Download className="size-3.5" aria-hidden="true" />
        </Button>
      )}
      <Button
        type="button"
        variant="ghost"
        size="icon-sm"
        className="text-(--danger-solid)/70 hover:text-(--danger-solid)"
        aria-label={`Delete ${dataset.name}`}
        onClick={() => onDelete(dataset.id)}
      >
        <Trash2 className="size-3.5" aria-hidden="true" />
      </Button>
    </div>
  )
}

export function DatasetTable({
  datasets,
  onEdit,
  onDelete,
  onDownload,
  action,
}: DatasetTableProps) {
  const [search, setSearch] = useState('')
  const [category, setCategory] = useState<DatasetCategory | 'ALL'>('ALL')
  const [sort, setSort] = useState<SortValue>('newest')
  const [view, setView] = useState<RecordsView>('table')
  const [page, setPage] = useState(1)

  const filtered = useMemo(() => {
    const query = search.trim().toLowerCase()
    const matches = datasets.filter((d) => {
      if (category !== 'ALL' && d.category !== category) return false
      if (
        query &&
        !d.name.toLowerCase().includes(query) &&
        !(d.description && d.description.toLowerCase().includes(query))
      ) {
        return false
      }
      return true
    })

    return matches.sort((a, b) => {
      switch (sort) {
        case 'newest':
          return new Date(b.created_at).getTime() - new Date(a.created_at).getTime()
        case 'oldest':
          return new Date(a.created_at).getTime() - new Date(b.created_at).getTime()
        case 'name-asc':
          return a.name.localeCompare(b.name)
        case 'name-desc':
          return b.name.localeCompare(a.name)
        case 'rows-desc':
          return (b.row_count ?? 0) - (a.row_count ?? 0)
        default:
          return 0
      }
    })
  }, [datasets, search, category, sort])

  const pageCount = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE))
  const effectivePage = Math.min(page, pageCount)
  const paginated = filtered.slice(
    (effectivePage - 1) * PAGE_SIZE,
    effectivePage * PAGE_SIZE,
  )

  if (datasets.length === 0) {
    return (
      <EmptyState
        icon={<Database />}
        title="No datasets yet"
        description="Upload a CSV file to get started with time-series data."
        action={action}
      />
    )
  }

  return (
    <section aria-label="Dataset records" className="flex w-full min-w-0 flex-col gap-3">
      <Toolbar aria-label="Dataset filters">
        <ToolbarSearch
          aria-label="Search datasets"
          placeholder="Search datasets"
          value={search}
          onValueChange={(v) => {
            setSearch(v)
            setPage(1)
          }}
        />

        <ToolbarFilters>
          <Select
            value={category}
            onValueChange={(v) => {
              setCategory(v as DatasetCategory | 'ALL')
              setPage(1)
            }}
          >
            <SelectTrigger aria-label="Filter by category" className="w-40">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectGroup>
                {ALL_CATEGORIES.map((c) => (
                  <SelectItem key={c} value={c}>
                    {CATEGORY_LABEL[c]}
                  </SelectItem>
                ))}
              </SelectGroup>
            </SelectContent>
          </Select>

          <Select value={sort} onValueChange={(v) => setSort(v as SortValue)}>
            <SelectTrigger aria-label="Sort datasets" className="w-40">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectGroup>
                {SORT_OPTIONS.map((o) => (
                  <SelectItem key={o.value} value={o.value}>
                    {o.label}
                  </SelectItem>
                ))}
              </SelectGroup>
            </SelectContent>
          </Select>
        </ToolbarFilters>

        <ToolbarActions>
          <ToggleGroup
            type="single"
            size="sm"
            value={view}
            onValueChange={(v) => {
              if (v) setView(v as RecordsView)
            }}
            aria-label="Records view"
          >
            <ToggleGroupItem value="table" aria-label="Table view">
              <Rows3 />
            </ToggleGroupItem>
            <ToggleGroupItem value="grid" aria-label="Card view">
              <LayoutGrid />
            </ToggleGroupItem>
          </ToggleGroup>
          {action}
        </ToolbarActions>
      </Toolbar>

      <ToolbarActiveFilters
        filters={[
          ...(search.trim()
            ? [
                {
                  key: 'search',
                  label: `“${search.trim()}”`,
                  onRemove: () => setSearch(''),
                },
              ]
            : []),
          ...(category !== 'ALL'
            ? [
                {
                  key: 'category',
                  label: CATEGORY_LABEL[category],
                  onRemove: () => setCategory('ALL'),
                },
              ]
            : []),
        ]}
        onClearAll={() => {
          setSearch('')
          setCategory('ALL')
          setPage(1)
        }}
      />

      {filtered.length === 0 ? (
        <EmptyState
          icon={<Database />}
          title="No matching datasets"
          description="Change the filter or search to see more datasets."
          onReset={
            search !== '' || category !== 'ALL' || sort !== 'newest'
              ? () => {
                  setSearch('')
                  setCategory('ALL')
                  setSort('newest')
                  setPage(1)
                }
              : undefined
          }
        />
      ) : view === 'table' ? (
        <Table framed>
          <TableHeader>
            <TableRow>
              <TableHead>Name</TableHead>
              <TableHead>Category</TableHead>
              <TableHead className="hidden sm:table-cell">Rows</TableHead>
              <TableHead className="hidden sm:table-cell">Size</TableHead>
              <TableHead className="text-right">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {paginated.map((ds) => {
              const dateRange = dateRangeOf(ds)

              return (
                <TableRow key={ds.id}>
                  <TableCell>
                    <div className="flex min-w-0 items-center gap-3">
                      <FileText className="size-4 shrink-0 text-(--text-soft)" aria-hidden="true" />
                      <div className="min-w-0 flex-1">
                        <Text size="sm" weight="semibold" tone="default" truncate>
                          {ds.name}
                        </Text>
                        <div className="flex items-center gap-2">
                          {ds.description && (
                            <Text variant="caption" tone="soft" truncate className="max-w-[260px]">
                              {ds.description}
                            </Text>
                          )}
                          {dateRange && (
                            <Text mono variant="caption" tone="muted" className="shrink-0">
                              {dateRange}
                            </Text>
                          )}
                        </div>
                      </div>
                    </div>
                  </TableCell>
                  <TableCell>
                    <Badge variant={CATEGORY_BADGE[ds.category] ?? 'neutral'} size="sm">
                      {ds.category.toLowerCase()}
                    </Badge>
                  </TableCell>
                  <TableCell className="hidden sm:table-cell">
                    <Text mono size="sm" tone="default">
                      {formatNumber(ds.row_count)}
                    </Text>
                  </TableCell>
                  <TableCell className="hidden sm:table-cell">
                    <Text mono size="sm" tone="default">
                      {formatBytes(ds.file_size_bytes)}
                    </Text>
                  </TableCell>
                  <TableCell>
                    <RowActions dataset={ds} onEdit={onEdit} onDelete={onDelete} onDownload={onDownload} className="justify-end" />
                  </TableCell>
                </TableRow>
              )
            })}
          </TableBody>
        </Table>
      ) : (
        <div aria-label="Dataset cards" className="@container min-w-0">
          <div className="grid grid-cols-1 gap-3 @xl:grid-cols-2 @5xl:grid-cols-3">
          {paginated.map((ds) => {
            const dateRange = dateRangeOf(ds)

            return (
              <Card key={ds.id} className="flex h-full min-w-0 flex-col gap-3 p-4">
                <div className="flex min-w-0 items-start gap-3">
                  <FileText className="mt-0.5 size-4 shrink-0 text-(--text-soft)" aria-hidden="true" />
                  <div className="flex min-w-0 flex-1 flex-col gap-1">
                    <Text size="sm" weight="semibold" tone="default" truncate title={ds.name}>
                      {ds.name}
                    </Text>
                    <Badge variant={CATEGORY_BADGE[ds.category] ?? 'neutral'} size="sm" className="self-start">
                      {ds.category.toLowerCase()}
                    </Badge>
                  </div>
                </div>

                <Text
                  variant="caption"
                  tone={ds.description ? 'soft' : 'muted'}
                  leading="relaxed"
                  className="line-clamp-2 min-h-[2lh] break-words"
                  title={ds.description ?? undefined}
                >
                  {ds.description || 'No description'}
                </Text>

                <div className="mt-auto flex min-w-0 items-end gap-3 border-t border-(--border-subtle) pt-3">
                  <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                    <Text mono variant="caption" tone="soft" truncate>
                      {ds.row_count != null ? `${formatNumber(ds.row_count)} rows` : '—'}
                      {' · '}
                      {formatBytes(ds.file_size_bytes)}
                    </Text>
                    <Text mono variant="caption" tone="muted" truncate title={dateRange ?? undefined}>
                      {dateRange ?? 'No date range'}
                    </Text>
                  </div>
                  <RowActions dataset={ds} onEdit={onEdit} onDelete={onDelete} onDownload={onDownload} className="-mb-1 -mr-1" />
                </div>
              </Card>
            )
          })}
          </div>
        </div>
      )}

      <DataPagination
        page={effectivePage}
        pageCount={pageCount}
        onPageChange={setPage}
        total={filtered.length}
        pageSize={PAGE_SIZE}
        itemLabel="datasets"
      />
    </section>
  )
}
