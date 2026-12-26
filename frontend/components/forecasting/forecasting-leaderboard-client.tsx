'use client'

import { useEffect, useState } from 'react'
import NextLink from 'next/link'
import { usePathname, useRouter, useSearchParams } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { ArrowRight, Plus, Trophy } from '@/components/ui/solar-icons'
import { DashboardPageShell } from '@/components/layout'
import {
  Alert,
  AlertDescription,
  AlertTitle,
  Button,
  EmptyState,
  Field,
  FieldLabel,
  PageHeader,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Stack,
} from '@/components/ui'
import { listForecastTasks, type ForecastTask } from '@/lib/api/forecast-tasks'
import { ChampionLeaderboardLoading } from './champion-leaderboard-loading'
import { ChampionLeaderboardPanel } from './champion-leaderboard-panel'
import { FORECAST_TYPE_LABELS } from './forecast-options'

export function ForecastingLeaderboardClient() {
  const { data: session, status } = useSession()
  const router = useRouter()
  const pathname = usePathname()
  const searchParams = useSearchParams()
  const token = session?.user?.accessToken ?? ''

  const [tasks, setTasks] = useState<ForecastTask[]>([])
  const [loadingTasks, setLoadingTasks] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const paramTaskId = Number(searchParams.get('taskId'))
  const requestedTaskId =
    Number.isInteger(paramTaskId) && paramTaskId > 0 ? paramTaskId : null

  const [selectedTaskId, setSelectedTaskId] = useState<number | null>(requestedTaskId)

  useEffect(() => {
    if (status === 'loading' || !token) return
    let cancelled = false
    listForecastTasks(undefined, token)
      .then((rows) => {
        if (cancelled) return
        setTasks(rows)
        setError(null)
        setSelectedTaskId((prev) => {
          if (requestedTaskId && rows.some((t) => t.id === requestedTaskId)) {
            return requestedTaskId
          }
          if (prev && rows.some((t) => t.id === prev)) return prev
          return rows[0]?.id ?? null
        })
      })
      .catch((err) => {
        if (!cancelled) {
          setError(
            err instanceof Error ? err.message : 'Failed to load forecast tasks.',
          )
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingTasks(false)
      })
    return () => {
      cancelled = true
    }
  }, [token, status, requestedTaskId])

  const isLoading = status === 'loading' || (Boolean(token) && loadingTasks)

  function handleSelectTask(nextIdStr: string) {
    const nextId = Number(nextIdStr)
    if (!Number.isInteger(nextId) || nextId <= 0) return
    setSelectedTaskId(nextId)
    const params = new URLSearchParams(searchParams.toString())
    params.set('taskId', String(nextId))
    router.replace(`${pathname}?${params.toString()}`)
  }

  if (isLoading) {
    return (
      <DashboardPageShell>
        <ChampionLeaderboardLoading />
      </DashboardPageShell>
    )
  }

  return (
    <DashboardPageShell>
      <Stack gap={6}>
        <PageHeader
          eyebrow="Forecasting Governance"
          title="Champion / Challenger Leaderboard"
          description="Compare completed model runs, configure automatic promotion hurdles, and audit every champion transition."
          icon={<Trophy className="size-4" aria-hidden="true" />}
          actions={
            selectedTaskId ? (
              <Button asChild variant="outline" size="sm">
                <NextLink href={`/forecasting/${selectedTaskId}`}>
                  Open task workbench
                  <ArrowRight className="size-3.5" aria-hidden="true" />
                </NextLink>
              </Button>
            ) : (
              <Button asChild variant="default" size="sm">
                <NextLink href="/forecasting/new">
                  <Plus className="size-3.5" aria-hidden="true" />
                  New forecast task
                </NextLink>
              </Button>
            )
          }
        >
          {tasks.length > 0 && (
            <div className="max-w-md pt-2">
              <Field>
                <FieldLabel htmlFor="leaderboard-task-select">Forecast Task</FieldLabel>
                <Select
                  value={selectedTaskId ? String(selectedTaskId) : ''}
                  onValueChange={handleSelectTask}
                >
                  <SelectTrigger id="leaderboard-task-select">
                    <SelectValue placeholder="Choose a forecast task" />
                  </SelectTrigger>
                  <SelectContent>
                    {tasks.map((task) => (
                      <SelectItem key={task.id} value={String(task.id)}>
                        {task.name} · {FORECAST_TYPE_LABELS[task.forecast_type] ?? task.forecast_type}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
            </div>
          )}
        </PageHeader>

        {error && (
          <Alert variant="danger">
            <AlertTitle>Could not load tasks</AlertTitle>
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}

        {tasks.length === 0 ? error === null && (
          <EmptyState
            icon={<Trophy className="size-6" aria-hidden="true" />}
            title="No forecast tasks yet"
            description="Create and run a forecast task first to compare candidate models on the champion/challenger leaderboard."
            action={
              <Button asChild variant="default">
                <NextLink href="/forecasting/new">
                  <Plus className="size-4" aria-hidden="true" />
                  Create forecast task
                </NextLink>
              </Button>
            }
          />
        ) : (
          selectedTaskId && (
            <ChampionLeaderboardPanel taskId={selectedTaskId} token={token} />
          )
        )}
      </Stack>
    </DashboardPageShell>
  )
}
