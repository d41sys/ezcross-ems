'use client'

import { useEffect, useState } from 'react'
import { activityHref } from '@/components/dashboard/activity-feed'
import {
  Alert, Badge, Button, DataPagination, EmptyState, Link, SkeletonTable,
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow, Text,
} from '@/components/ui'
import { getActivity, type ActivityCategory, type ActivityPage } from '@/lib/api/activity'
import { formatDate } from '@/lib/formatters'

const PAGE_SIZE = 25
const REFRESH_MS = 8_000
const FILTERS: Record<string, ActivityCategory[]> = {
  All: [],
  Runs: ['simulation', 'forecast', 'optimisation'],
  Environments: ['environment'],
  Datasets: ['dataset'],
}
const KIND_LABELS: Record<ActivityCategory, string> = {
  simulation: 'Experiment',
  forecast: 'Forecast',
  optimisation: 'Optimisation',
  environment: 'Environment',
  dataset: 'Dataset',
  schedule: 'Schedule',
}

type Load = { key: string } & ({ data: ActivityPage } | { error: true })

export function WorkspaceInventory({ token }: { token: string }) {
  const [filter, setFilter] = useState('All')
  const [page, setPage] = useState(1)
  const [retries, setRetries] = useState(0)
  const [load, setLoad] = useState<Load>()
  const key = `${filter}:${page}`
  const current = load?.key === key ? load : undefined
  const data = current && 'data' in current ? current.data : undefined
  const failed = current && 'error' in current

  useEffect(() => {
    const request = new AbortController()
    let timer: ReturnType<typeof setTimeout> | undefined
    let pending = false

    async function refresh() {
      clearTimeout(timer)
      if (request.signal.aborted || pending || document.hidden) return
      pending = true
      try {
        const result = await getActivity(token, {
          inventory: true,
          categories: FILTERS[filter],
          skip: (page - 1) * PAGE_SIZE,
          limit: PAGE_SIZE,
        }, request.signal)
        if (request.signal.aborted) return
        const lastPage = Math.max(1, Math.ceil(result.total / PAGE_SIZE))
        if (page > lastPage) setPage(lastPage)
        else setLoad({ key, data: result })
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

  return (
    <section aria-labelledby="workspace-inventory-title" className="mx-auto flex min-h-0 w-full max-w-5xl flex-1 flex-col gap-3 px-4 pb-4">
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-2">
        <Text as="h2" weight="semibold" id="workspace-inventory-title">Workspace inventory</Text>
        <div role="group" aria-label="Inventory type" className="flex flex-wrap gap-1">
          {Object.keys(FILTERS).map((name) => (
            <Button
              key={name}
              size="sm"
              variant={name === filter ? 'secondary' : 'ghost'}
              aria-pressed={name === filter}
              onClick={() => {
                setFilter(name)
                setPage(1)
              }}
            >
              {name}
            </Button>
          ))}
        </div>
      </div>
      {failed ? (
        <Alert variant="danger" title="Inventory did not load" action={
          <Button size="sm" variant="outline" onClick={() => setRetries((count) => count + 1)}>Retry</Button>
        } />
      ) : !data ? (
        <div role="status" aria-label="Loading inventory"><SkeletonTable rows={5} columns={4} /></div>
      ) : data.items.length === 0 ? (
        <EmptyState title={filter === 'All' ? 'Inventory is empty' : `No ${filter.toLowerCase()} yet`} />
      ) : (
        <>
          <div className="min-h-0 flex-1 overflow-y-auto">
            <Table framed aria-label="Workspace items">
              <TableHeader>
                <TableRow>
                  <TableHead scope="col">Name</TableHead>
                  <TableHead scope="col">Type</TableHead>
                  <TableHead scope="col">Status</TableHead>
                  <TableHead scope="col">Created</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {data.items.map((item) => {
                  const href = activityHref(item)
                  return (
                    <TableRow key={item.id}>
                      <TableCell>
                        {href ? <Link href={href} variant="subtle" animation="none">{item.objectName}</Link> : item.objectName}
                        {item.environmentName && item.objectType !== 'environment' && (
                          <Text variant="caption" className="block">{item.environmentName}</Text>
                        )}
                      </TableCell>
                      <TableCell>{KIND_LABELS[item.category]}</TableCell>
                      <TableCell>{item.status ? <Badge status={item.status} size="xs" /> : <Badge variant="neutral" size="xs">Uploaded</Badge>}</TableCell>
                      <TableCell><time dateTime={item.occurredAt}>{formatDate(item.occurredAt, 'short')}</time></TableCell>
                    </TableRow>
                  )
                })}
              </TableBody>
            </Table>
          </div>
          <DataPagination
            page={page}
            pageCount={Math.ceil(data.total / PAGE_SIZE)}
            pageSize={PAGE_SIZE}
            total={data.total}
            itemLabel="items"
            onPageChange={setPage}
          />
        </>
      )}
    </section>
  )
}
