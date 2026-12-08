'use client'

import { useEffect, useEffectEvent, useState } from 'react'
import { usePathname, useRouter, useSearchParams } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { History } from '@/components/ui/solar-icons'

import { ACTIVITY_CATEGORIES, ActivityTimeline } from '@/components/dashboard/activity-feed'
import { ACTIVITY_DESCRIPTION, ActivityRowsSkeleton } from '@/components/dashboard/dashboard-skeleton'
import { DashboardPageShell } from '@/components/layout'
import {
  Alert,
  Badge,
  Button,
  DataPagination,
  EmptyState,
  PageHeader,
  Text,
  Toolbar,
  ToolbarActiveFilters,
  ToolbarFacetFilter,
  ToolbarFilters,
  ToolbarSearch,
  type ToolbarActiveFilter,
} from '@/components/ui'
import { getEnvironments, type Environment } from '@/lib/api'
import { getActivity, type ActivityCategory, type ActivityItem, type ActivityPage } from '@/lib/api/activity'
import { formatDate } from '@/lib/formatters'

const ACTIVITY_PAGE_SIZE = 25

const CATEGORY_LABEL = Object.fromEntries(ACTIVITY_CATEGORIES.map((c) => [c.value, c.label])) as Record<ActivityCategory, string>

/** Day heading for a group: "Today", "Yesterday", else "26 September 2026". */
function dayLabel(key: string): string {
  const day = new Date(key)
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  const days = Math.round((today.getTime() - day.getTime()) / 86_400_000)
  if (days === 0) return 'Today'
  if (days === 1) return 'Yesterday'
  return formatDate(day, 'long')
}

/** Newest-first entries split into local calendar days, order preserved. */
function groupByDay(items: ActivityItem[]): { key: string; items: ActivityItem[] }[] {
  const groups: { key: string; items: ActivityItem[] }[] = []
  for (const item of items) {
    const at = new Date(item.occurredAt)
    const key = new Date(at.getFullYear(), at.getMonth(), at.getDate()).toISOString()
    const last = groups.at(-1)
    if (last?.key === key) last.items.push(item)
    else groups.push({ key, items: [item] })
  }
  return groups
}

/**
 * Activity page: the whole change log (environments, simulations, forecasts, optimisations,
 * schedules, datasets) as a git-log style timeline grouped by day. Filters live in the URL
 * (`?category=forecast&environment=12&q=…&page=2`) so a filtered log can be linked.
 */
export function ActivityClient() {
  const { data: session, status } = useSession()
  const router = useRouter()
  const pathname = usePathname()
  const params = useSearchParams()
  const token = session?.user?.accessToken

  const categories = params.getAll('category').filter((value): value is ActivityCategory => value in CATEGORY_LABEL)
  const environmentIds = params.getAll('environment').map(Number).filter(Number.isInteger)
  const search = params.get('q') ?? ''
  const page = Math.max(1, Number(params.get('page')) || 1)
  const filterKey = params.toString()

  const [query, setQuery] = useState(search)
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [result, setResult] = useState<ActivityPage | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [reloadKey, setReloadKey] = useState(0)

  function navigate(next: { categories?: string[]; environmentIds?: number[]; search?: string; page?: number }) {
    const qs = new URLSearchParams()
    for (const value of next.categories ?? categories) qs.append('category', value)
    for (const id of next.environmentIds ?? environmentIds) qs.append('environment', String(id))
    const q = (next.search ?? search).trim()
    if (q) qs.set('q', q)
    const nextPage = next.page ?? 1
    if (nextPage > 1) qs.set('page', String(nextPage))
    router.replace(qs.size ? `${pathname}?${qs.toString()}` : pathname, { scroll: false })
  }

  // Debounce typing into the URL; the URL drives the fetch below. The search is applied to the
  // filters current when the timer fires, so a filter changed meanwhile is kept.
  const commitSearch = useEffectEvent(() => {
    if (query.trim() !== search.trim()) navigate({ search: query })
  })
  useEffect(() => {
    const timer = setTimeout(commitSearch, 300)
    return () => clearTimeout(timer)
  }, [query])

  useEffect(() => {
    if (!token) return
    let ignore = false
    getEnvironments(token).then(
      (data) => !ignore && setEnvironments(data),
      () => undefined,
    )
    return () => {
      ignore = true
    }
  }, [token])

  const queryKey = `${token}|${status}|${filterKey}|${reloadKey}`
  const [prevQueryKey, setPrevQueryKey] = useState(queryKey)
  if (prevQueryKey !== queryKey) {
    setPrevQueryKey(queryKey)
    if (status === 'authenticated' && token) {
      setResult(null)
      setError(null)
    }
  }

  useEffect(() => {
    if (status === 'loading') return
    if (status === 'unauthenticated') {
      router.push('/auth/login')
      return
    }
    if (!token) return
    let ignore = false
    getActivity(token, {
      categories,
      environmentIds,
      search,
      skip: (page - 1) * ACTIVITY_PAGE_SIZE,
      limit: ACTIVITY_PAGE_SIZE,
    }).then(
      (data) => !ignore && setResult(data),
      (loadError: unknown) => !ignore && setError(loadError instanceof Error ? loadError.message : String(loadError)),
    )
    return () => {
      ignore = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the URL (`filterKey`) is the single source of the query
  }, [token, status, filterKey, reloadKey])

  const environmentName = new Map(environments.map((env) => [env.id, env.name]))
  const activeFilters: ToolbarActiveFilter[] = [
    ...categories.map((value) => ({
      key: `category-${value}`,
      label: CATEGORY_LABEL[value],
      onRemove: () => navigate({ categories: categories.filter((c) => c !== value) }),
    })),
    ...environmentIds.map((id) => ({
      key: `environment-${id}`,
      label: environmentName.get(id) ?? `Environment ${id}`,
      onRemove: () => navigate({ environmentIds: environmentIds.filter((e) => e !== id) }),
    })),
  ]
  const filtered = activeFilters.length > 0 || search.trim() !== ''
  const clearAll = () => {
    setQuery('')
    navigate({ categories: [], environmentIds: [], search: '' })
  }

  return (
    <DashboardPageShell
      header={
        <PageHeader
          back={{ href: '/dashboard', label: 'Dashboard' }}
          title="Activity"
          description={ACTIVITY_DESCRIPTION}
        />
      }
    >
      <div className="flex flex-col gap-3">
        <Toolbar aria-label="Activity filters">
          <ToolbarSearch value={query} onValueChange={setQuery} placeholder="Search activity" />
          <ToolbarFilters>
            <ToolbarFacetFilter
              title="Type"
              options={ACTIVITY_CATEGORIES.map(({ value, label }) => ({ value, label }))}
              selected={categories}
              onSelectedChange={(next) => navigate({ categories: next })}
            />
            <ToolbarFacetFilter
              title="Environment"
              options={environments.map((env) => ({ value: String(env.id), label: env.name }))}
              selected={environmentIds.map(String)}
              onSelectedChange={(next) => navigate({ environmentIds: next.map(Number) })}
            />
          </ToolbarFilters>
        </Toolbar>
        <ToolbarActiveFilters filters={activeFilters} onClearAll={clearAll} />
      </div>

      {error ? (
        <Alert
          variant="danger"
          title="Activity could not be loaded"
          description={error}
          action={
            <Button type="button" variant="secondary" size="sm" onClick={() => setReloadKey((key) => key + 1)}>
              Try again
            </Button>
          }
        />
      ) : result === null ? (
        <div role="status" aria-label="Loading activity" className="flex flex-col gap-3">
          <Text className="sr-only">Loading activity</Text>
          <ActivityRowsSkeleton rows={8} />
        </div>
      ) : result.items.length === 0 ? (
        filtered ? (
          <EmptyState
            variant="dashed"
            icon={<History />}
            title="No matching activity"
            description="Try another search, type or environment."
            onReset={clearAll}
          />
        ) : (
          <EmptyState
            variant="dashed"
            icon={<History />}
            title="No activity yet"
            description="Creating environments, running simulations and forecasts, and scheduling runs all show up here."
          />
        )
      ) : (
        <>
          <div className="flex flex-col gap-6">
            {groupByDay(result.items).map((group) => (
              <section key={group.key} aria-label={dayLabel(group.key)} className="flex flex-col gap-2">
                <div className="flex items-center gap-2 border-b border-(--border-subtle) pb-2">
                  <Text as="h2" variant="eyebrow">
                    {dayLabel(group.key)}
                  </Text>
                  <Badge size="xs" variant="neutral" mono>
                    {group.items.length}
                  </Badge>
                </div>
                <ActivityTimeline items={group.items} />
              </section>
            ))}
          </div>
          <DataPagination
            page={page}
            pageCount={Math.ceil(result.total / ACTIVITY_PAGE_SIZE)}
            onPageChange={(next) => navigate({ page: next })}
            total={result.total}
            pageSize={ACTIVITY_PAGE_SIZE}
            itemLabel="changes"
          />
        </>
      )}
    </DashboardPageShell>
  )
}
