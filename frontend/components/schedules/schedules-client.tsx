'use client'

import { useEffect, useMemo, useState } from 'react'
import { CalendarClock } from '@/components/ui/solar-icons'
import { useSession } from 'next-auth/react'
import {
  Alert,
  Button,
  DataPagination,
  EmptyState,
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Toolbar,
  ToolbarFilters,
  ToolbarSearch,
} from '@/components/ui'
import { getExperiments, type Experiment } from '@/lib/api/experiments'
import type { Schedule } from '@/lib/api/schedules'
import { ScheduleResultCard } from './schedule-result-card'

type StatusFilter = 'all' | 'active' | 'paused'
type SortValue = 'newest' | 'oldest' | 'name-asc' | 'name-desc'

const STATUS_OPTIONS: { value: StatusFilter; label: string }[] = [
  { value: 'all', label: 'All schedules' },
  { value: 'active', label: 'Active' },
  { value: 'paused', label: 'Paused' },
]

const SORT_OPTIONS: { value: SortValue; label: string }[] = [
  { value: 'newest', label: 'Newest first' },
  { value: 'oldest', label: 'Oldest first' },
  { value: 'name-asc', label: 'Name: A–Z' },
  { value: 'name-desc', label: 'Name: Z–A' },
]

const PAGE_SIZE = 6

function sortSchedules(list: Schedule[], sort: SortValue): Schedule[] {
  const sorted = [...list]
  switch (sort) {
    case 'newest':
      return sorted.sort(
        (a, b) => new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime(),
      )
    case 'oldest':
      return sorted.sort(
        (a, b) => new Date(a.createdAt).getTime() - new Date(b.createdAt).getTime(),
      )
    case 'name-asc':
      return sorted.sort((a, b) => a.name.localeCompare(b.name))
    case 'name-desc':
      return sorted.sort((a, b) => b.name.localeCompare(a.name))
  }
}

export interface SchedulesClientProps {
  schedules: Schedule[]
  onToggle: (schedule: Schedule) => void
  onRequestDelete: (schedule: Schedule) => void
}

export function SchedulesClient({
  schedules,
  onToggle,
  onRequestDelete,
}: SchedulesClientProps) {
  const { data: session } = useSession()
  const [experiments, setExperiments] = useState<Experiment[]>([])
  const [experimentsError, setExperimentsError] = useState<string | null>(null)
  const [reloadKey, setReloadKey] = useState(0)
  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all')
  const [sort, setSort] = useState<SortValue>('newest')
  const [page, setPage] = useState(1)

  // Load experiment details once so the card can show full metrics for the latest run.
  useEffect(() => {
    const token = session?.user?.accessToken
    if (!token) return
    let cancelled = false
    getExperiments(token)
      .then((data) => {
        if (cancelled) return
        setExperiments(data)
        setExperimentsError(null)
      })
      .catch((err: unknown) => {
        if (cancelled) return
        setExperimentsError(
          err instanceof Error && err.message
            ? err.message
            : 'Could not load experiment metrics for scheduled runs.',
        )
      })
    return () => {
      cancelled = true
    }
  }, [session?.user?.accessToken, reloadKey])

  const experimentById = useMemo(() => {
    const map = new Map<number, Experiment>()
    for (const exp of experiments) map.set(exp.id, exp)
    return map
  }, [experiments])

  const filtered = useMemo(() => {
    const query = search.trim().toLowerCase()
    const matches = schedules.filter((s) => {
      if (statusFilter === 'active' && !s.enabled) return false
      if (statusFilter === 'paused' && s.enabled) return false
      if (query && !s.name.toLowerCase().includes(query)) return false
      return true
    })
    return sortSchedules(matches, sort)
  }, [schedules, search, statusFilter, sort])

  const pageCount = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE))
  const effectivePage = Math.min(page, pageCount)
  const paginated = filtered.slice((effectivePage - 1) * PAGE_SIZE, effectivePage * PAGE_SIZE)

  return (
    <div className="flex flex-col gap-4">
      <Toolbar aria-label="Schedule filters">
        <ToolbarSearch
          aria-label="Search schedules"
          value={search}
          onValueChange={(v) => {
            setSearch(v)
            setPage(1)
          }}
          placeholder="Search schedules"
        />

        <ToolbarFilters>
          <Select
            value={statusFilter}
            onValueChange={(v) => {
              setStatusFilter(v as StatusFilter)
              setPage(1)
            }}
          >
            <SelectTrigger aria-label="Filter by status" className="w-40">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectGroup>
                {STATUS_OPTIONS.map((o) => (
                  <SelectItem key={o.value} value={o.value}>
                    {o.label}
                  </SelectItem>
                ))}
              </SelectGroup>
            </SelectContent>
          </Select>

          <Select value={sort} onValueChange={(v) => setSort(v as SortValue)}>
            <SelectTrigger aria-label="Sort schedules" className="w-40">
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
      </Toolbar>

      {experimentsError && (
        <Alert
          variant="warning"
          title="Some run metrics could not be loaded"
          description={experimentsError}
          action={
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => {
                setExperimentsError(null)
                setReloadKey((k) => k + 1)
              }}
            >
              Retry
            </Button>
          }
        />
      )}

      {/* Schedule cards list */}
      {filtered.length === 0 ? (
        <EmptyState
          icon={<CalendarClock className="size-5" aria-hidden="true" />}
          title={schedules.length > 0 ? 'No matching schedules' : 'No schedules yet'}
          description={
            schedules.length > 0
              ? 'Change the filter or search to see more schedules.'
              : 'Create a recurring schedule to run experiments automatically.'
          }
        />
      ) : (
        <>
          <div className="flex flex-col gap-3">
            {paginated.map((schedule) => (
              <ScheduleResultCard
                key={schedule.id}
                schedule={schedule}
                lastRun={
                  schedule.lastRunExperimentId
                    ? experimentById.get(schedule.lastRunExperimentId) ?? null
                    : null
                }
                onToggle={onToggle}
                onRequestDelete={onRequestDelete}
              />
            ))}
          </div>
          <DataPagination
            page={effectivePage}
            pageCount={pageCount}
            onPageChange={setPage}
            total={filtered.length}
            pageSize={PAGE_SIZE}
            itemLabel="schedules"
          />
        </>
      )}
    </div>
  )
}
