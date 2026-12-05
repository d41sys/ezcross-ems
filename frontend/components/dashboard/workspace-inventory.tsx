'use client'

import { useEffect, useMemo, useState } from 'react'
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion'
import { activityHref } from '@/components/dashboard/activity-feed'
import {
  Alert,
  ArrowLeftWorkbenchIcon,
  ArrowUpRightWorkbenchIcon,
  Badge,
  Button,
  CalendarWorkbenchIcon,
  CloseWorkbenchIcon,
  DataPagination,
  DatasetsIcon,
  DispatchWaveIcon,
  EmptyState,
  EnvironmentsIcon,
  ForecastingAlgorithmsIcon,
  Input,
  InventoryWorkbenchIcon,
  Link,
  SearchWorkbenchIcon,
  SkeletonTable,
  Spinner,
  Table,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
  ToggleGroup,
  type WorkbenchIcon,
} from '@/components/ui'
import { getActivity, type ActivityCategory, type ActivityPage } from '@/lib/api/activity'
import { formatDate } from '@/lib/formatters'
import { cn } from '@/lib/utils'

const PAGE_SIZE = 20
const REFRESH_MS = 8_000

const FILTER_ORDER = ['All', 'Runs', 'Environments', 'Datasets'] as const
type FilterKey = (typeof FILTER_ORDER)[number]

const FILTERS: Record<FilterKey, ActivityCategory[]> = {
  All: [],
  Runs: ['simulation', 'forecast', 'optimisation'],
  Environments: ['environment'],
  Datasets: ['dataset'],
}

const KIND_META: Record<ActivityCategory, { label: string; icon: WorkbenchIcon }> = {
  simulation: { label: 'Experiment', icon: DispatchWaveIcon },
  forecast: { label: 'Forecast', icon: ForecastingAlgorithmsIcon },
  optimisation: { label: 'Optimisation', icon: DispatchWaveIcon },
  environment: { label: 'Environment', icon: EnvironmentsIcon },
  dataset: { label: 'Dataset', icon: DatasetsIcon },
  schedule: { label: 'Schedule', icon: CalendarWorkbenchIcon },
}

const INVENTORY_EASE = [0.16, 1, 0.3, 1] as const

type Load = { key: string } & ({ data: ActivityPage } | { error: true })

export interface WorkspaceInventoryProps {
  token: string
  onClose?: () => void
}

/**
 * Full-height workbench inventory surface.
 * Uses one bordered card with sticky table headers, single scroll area (zero bottom clipping),
 * unified concentric filter tabs, search, persistent pagination with gliding active pill,
 * and directional slide transitions across filter and page changes.
 */
export function WorkspaceInventory({ token, onClose }: WorkspaceInventoryProps) {
  const reduceMotion = useReducedMotion()
  const [filter, setFilter] = useState<FilterKey>('All')
  const [page, setPage] = useState(1)
  const [direction, setDirection] = useState<1 | -1>(1)
  const [query, setQuery] = useState('')
  const [retries, setRetries] = useState(0)
  const [load, setLoad] = useState<Load>()
  const [lastData, setLastData] = useState<ActivityPage | undefined>(undefined)

  const key = `${filter}:${page}`
  const isCurrent = load?.key === key
  const failed = isCurrent && 'error' in load
  const freshData = isCurrent && 'data' in load ? load.data : undefined
  // Keep previous page/filter rows visible during quick fetches so pagination never unmounts or flashes.
  const data = freshData ?? lastData
  const fetching = !isCurrent && !failed

  useEffect(() => {
    const request = new AbortController()
    let timer: ReturnType<typeof setTimeout> | undefined
    let pending = false

    async function refresh() {
      clearTimeout(timer)
      if (request.signal.aborted || pending || document.hidden) return
      pending = true
      try {
        const result = await getActivity(
          token,
          {
            inventory: true,
            categories: FILTERS[filter],
            skip: (page - 1) * PAGE_SIZE,
            limit: PAGE_SIZE,
          },
          request.signal,
        )
        if (request.signal.aborted) return
        const lastPage = Math.max(1, Math.ceil(result.total / PAGE_SIZE))
        if (page > lastPage) setPage(lastPage)
        else {
          setLoad({ key, data: result })
          setLastData(result)
        }
      } catch {
        if (!request.signal.aborted) setLoad({ key, error: true })
      } finally {
        pending = false
        if (!request.signal.aborted && !document.hidden) timer = setTimeout(refresh, REFRESH_MS)
      }
    }

    const visibilityChanged = () => {
      if (document.hidden) clearTimeout(timer)
      else void refresh()
    }
    document.addEventListener('visibilitychange', visibilityChanged)
    void refresh()
    return () => {
      request.abort()
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', visibilityChanged)
    }
  }, [filter, page, key, retries, token])

  const handleFilterChange = (next: FilterKey) => {
    const prevIdx = FILTER_ORDER.indexOf(filter)
    const nextIdx = FILTER_ORDER.indexOf(next)
    setDirection(nextIdx >= prevIdx ? 1 : -1)
    setFilter(next)
    setPage(1)
  }

  const handlePageChange = (next: number) => {
    setDirection(next >= page ? 1 : -1)
    setPage(next)
  }

  const trimmedQuery = query.trim().toLowerCase()
  const visibleItems = useMemo(() => {
    if (!data) return []
    if (!trimmedQuery) return data.items
    return data.items.filter(
      (item) =>
        item.objectName.toLowerCase().includes(trimmedQuery) ||
        (item.environmentName?.toLowerCase().includes(trimmedQuery) ?? false) ||
        KIND_META[item.category].label.toLowerCase().includes(trimmedQuery),
    )
  }, [data, trimmedQuery])

  const pageCount = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1

  return (
    <section
      aria-labelledby="workspace-inventory-title"
      className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-xl border border-(--border-default) bg-(--surface-bg)"
    >
      {/* Top workbench panel header */}
      <header className="flex shrink-0 flex-col gap-2.5 border-b border-(--border-subtle) px-3.5 py-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2">
            <span className="flex size-7 shrink-0 items-center justify-center rounded-[7px] border border-(--border-subtle) bg-(--surface-subtle) text-(--accent-text)">
              <InventoryWorkbenchIcon className="size-3.5" aria-hidden="true" />
            </span>
            <div className="flex min-w-0 items-baseline gap-2">
              <Text as="h2" variant="heading" id="workspace-inventory-title" className="truncate">
                Workspace inventory
              </Text>
              {data ? (
                <span className="shrink-0 rounded-[6px] border border-(--border-subtle) bg-(--surface-subtle) px-1.5 py-0.5 text-[11px] font-medium tabular-nums text-(--text-muted)">
                  {data.total} {data.total === 1 ? 'item' : 'items'}
                </span>
              ) : null}
              {fetching && data ? (
                <Spinner size="xs" ariaLabel="Updating inventory" className="ml-0.5 shrink-0" />
              ) : null}
            </div>
          </div>

          {onClose ? (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={onClose}
              className="h-7 gap-1.5 rounded-[6px] px-2 text-xs text-(--text-soft) hover:text-(--text-default)"
            >
              <ArrowLeftWorkbenchIcon className="size-3.5" aria-hidden="true" />
              Back to Home
            </Button>
          ) : null}
        </div>

        {/* Unified concentric filter strip + search control */}
        <div className="flex flex-wrap items-center justify-between gap-2.5">
          <ToggleGroup
            size="sm"
            aria-label="Inventory type"
            value={filter}
            onChange={(next) => handleFilterChange(next as FilterKey)}
            options={FILTER_ORDER.map((name) => ({ value: name, label: name }))}
          />

          <div className="relative w-full sm:w-56">
            <SearchWorkbenchIcon
              className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-(--text-muted)"
              aria-hidden="true"
            />
            <Input
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              aria-label="Filter inventory items"
              placeholder="Filter current page…"
              className="h-7 rounded-[8px] pr-7 pl-8 text-xs shadow-none"
            />
            {query ? (
              <Button
                type="button"
                variant="bare"
                size="bare"
                aria-label="Clear filter"
                onClick={() => setQuery('')}
                className="absolute top-1/2 right-1.5 flex size-5 -translate-y-1/2 items-center justify-center rounded-[5px] text-(--text-muted) hover:bg-(--surface-hover) hover:text-(--text-default)"
              >
                <CloseWorkbenchIcon className="size-3" aria-hidden="true" />
              </Button>
            ) : null}
          </div>
        </div>
      </header>

      {/* Single-scroll table body with consistent 14px (p-3.5) panel inset around the framed table */}
      <div className="flex min-h-0 flex-1 flex-col overflow-hidden p-3.5">
        {failed ? (
          <div className="flex flex-1 items-center justify-center p-6">
            <Alert
              className="w-full max-w-md"
              variant="danger"
              title="Inventory did not load"
              description="Could not fetch workspace items from the server."
              action={
                <Button size="sm" variant="outline" onClick={() => setRetries((count) => count + 1)}>
                  Retry
                </Button>
              }
            />
          </div>
        ) : !data ? (
          <div role="status" aria-label="Loading inventory">
            <SkeletonTable rows={7} columns={4} />
          </div>
        ) : visibleItems.length === 0 ? (
          <div className="flex flex-1 items-center justify-center p-8">
            <EmptyState
              size="compact"
              title={
                trimmedQuery
                  ? `No matches for "${query.trim()}"`
                  : filter === 'All'
                    ? 'Inventory is empty'
                    : `No ${filter.toLowerCase()} yet`
              }
              description={
                trimmedQuery
                  ? 'Try clearing the filter or switching category.'
                  : 'Environments, datasets, and simulation or optimisation runs appear here.'
              }
              action={
                trimmedQuery ? (
                  <Button type="button" size="sm" variant="outline" onClick={() => setQuery('')}>
                    Clear filter
                  </Button>
                ) : undefined
              }
            />
          </div>
        ) : (
          <div className={cn('flex min-h-0 flex-1 flex-col overflow-hidden transition-opacity duration-150', fetching && 'opacity-70')}>
            <Table
              framed
              scrollable
              stickyHeader
              maxHeightClassName="h-full"
              aria-label="Workspace items"
            >
              <TableHeader>
                <TableRow className="hover:bg-transparent">
                  <TableHead scope="col" className="h-9 px-4 text-[11px] font-medium text-(--text-muted)">
                    Item
                  </TableHead>
                  <TableHead scope="col" className="h-9 w-36 px-4 text-[11px] font-medium text-(--text-muted)">
                    Type
                  </TableHead>
                  <TableHead scope="col" className="h-9 w-32 px-4 text-[11px] font-medium text-(--text-muted)">
                    Status
                  </TableHead>
                  <TableHead scope="col" numeric className="h-9 w-36 px-4 text-[11px] font-medium text-(--text-muted)">
                    Created
                  </TableHead>
                  <TableHead scope="col" className="h-9 w-10 px-3" aria-label="Open" />
                </TableRow>
              </TableHeader>
              <AnimatePresence mode="wait" initial={false}>
                <motion.tbody
                  key={`${filter}:${page}`}
                  initial={reduceMotion ? false : { opacity: 0, x: direction * 10 }}
                  animate={{ opacity: 1, x: 0 }}
                  exit={reduceMotion ? { opacity: 0 } : { opacity: 0, x: direction * -8 }}
                  transition={{ duration: 0.16, ease: INVENTORY_EASE }}
                  className="[&_tr:last-child]:border-0"
                >
                  {visibleItems.map((item) => {
                    const href = activityHref(item)
                    const meta = KIND_META[item.category]
                    const Icon = meta.icon
                    const isRun = item.objectType === 'experiment' || item.objectType === 'environment_run'
                    const subtitle = [
                      item.environmentName && item.objectType !== 'environment' ? item.environmentName : null,
                      isRun ? `Run #${item.objectId}` : null,
                    ]
                      .filter(Boolean)
                      .join(' · ')
                    return (
                      <TableRow key={item.id} className="group/inv-row">
                        <TableCell className="px-4 py-2.5">
                          <div className="flex min-w-0 items-center gap-2.5">
                            <span className="flex size-7 shrink-0 items-center justify-center rounded-[6px] border border-(--border-subtle) bg-(--surface-subtle) text-(--text-muted) transition-colors duration-150 group-hover/inv-row:border-(--border-default) group-hover/inv-row:text-(--accent-text)">
                              <Icon className="size-3.5" aria-hidden="true" />
                            </span>
                            <div className="flex min-w-0 flex-col">
                              {href ? (
                                <Link
                                  href={href}
                                  variant="subtle"
                                  animation="none"
                                  className="truncate text-xs font-medium text-(--text-default) hover:text-(--accent-text)"
                                >
                                  {item.objectName}
                                </Link>
                              ) : (
                                <span className="truncate text-xs font-medium text-(--text-default)">
                                  {item.objectName}
                                </span>
                              )}
                              {subtitle ? (
                                <Text variant="caption" truncate className="text-[11px] text-(--text-muted)">
                                  {subtitle}
                                </Text>
                              ) : null}
                            </div>
                          </div>
                        </TableCell>
                        <TableCell className="px-4 py-2.5">
                          <span className="inline-flex items-center rounded-[6px] border border-(--border-subtle) bg-(--surface-subtle) px-2 py-0.5 text-[11px] font-medium text-(--text-soft)">
                            {meta.label}
                          </span>
                        </TableCell>
                        <TableCell className="px-4 py-2.5">
                          {item.status ? (
                            <Badge status={item.status} size="xs" />
                          ) : (
                            <Badge variant="neutral" size="xs">
                              Uploaded
                            </Badge>
                          )}
                        </TableCell>
                        <TableCell numeric className="px-4 py-2.5 text-(--text-muted)">
                          <time dateTime={item.occurredAt}>{formatDate(item.occurredAt, 'short')}</time>
                        </TableCell>
                        <TableCell className="px-3 py-2.5 text-right">
                          {href ? (
                            <Link
                              href={href}
                              variant="muted"
                              animation="none"
                              aria-label={`Open ${item.objectName}`}
                              className="inline-flex size-6 items-center justify-center rounded-[6px] text-(--text-muted) opacity-45 transition-[opacity,color,transform] duration-150 group-focus-within/inv-row:opacity-100 group-hover/inv-row:opacity-100 hover:text-(--text-default)"
                            >
                              <ArrowUpRightWorkbenchIcon className="size-3.5" aria-hidden="true" />
                            </Link>
                          ) : null}
                        </TableCell>
                      </TableRow>
                    )
                  })}
                </motion.tbody>
              </AnimatePresence>
            </Table>
          </div>
        )}
      </div>

      {/* Persistent anchored footer bar — stays mounted across page changes so pagination glides smoothly */}
      {data && !failed ? (
        <footer className="shrink-0 px-3.5 pt-0 pb-3">
          <DataPagination
            page={page}
            pageCount={pageCount}
            pageSize={PAGE_SIZE}
            total={data.total}
            itemLabel="items"
            onPageChange={handlePageChange}
          />
        </footer>
      ) : null}
    </section>
  )
}
