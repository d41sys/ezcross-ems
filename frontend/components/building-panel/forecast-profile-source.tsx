'use client'

import { useEffect, useMemo, useState } from 'react'
import {
  Alert,
  Button,
  Link,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Spinner,
  Text,
} from '@/components/ui'
import type { BuildingProfileKind } from '@/lib/api/comparisons'
import { getExperimentResults } from '@/lib/api/experiments'
import {
  createForecastTask,
  listForecastTaskRuns,
  type ForecastTask,
  type ForecastTaskRun,
  type ForecastType,
} from '@/lib/api/forecast-tasks'
import { normalizeForecastRows } from '@/components/forecasting/results/run-data'
import { formatDateTime } from '@/lib/formatters'
import { forecastToProfileCsv, type ForecastProfile } from './forecast-profile'

const FORECAST_TYPE: Record<BuildingProfileKind, ForecastType> = { demand: 'electric_demand', pv: 'pv_generation' }
const NOUN: Record<BuildingProfileKind, string> = { demand: 'demand', pv: 'PV generation' }

export interface ForecastProfileSourceProps {
  kind: BuildingProfileKind
  token: string
  /** Names a forecast created from here, so it traces back to this building. */
  context: string
  /** Every forecast task (`null` while loading); only the ones of the profile's kind are offered. */
  tasks: readonly ForecastTask[] | null
  onTaskCreated: (task: ForecastTask) => void
  /** Upload the run's values as the building's profile. */
  onImport: (file: File) => void
  disabled: boolean
}

const isCompleted = (run: ForecastTaskRun) => run.status.toLowerCase() === 'completed'

/**
 * Use a completed forecast run as the building's demand or PV profile. Its values are checked
 * against the profile format first; a run that does not cover a whole hourly year says why and
 * cannot be imported.
 */
export function ForecastProfileSource({ kind, token, context, tasks, onTaskCreated, onImport, disabled }: ForecastProfileSourceProps) {
  const options = useMemo(() => (tasks ?? []).filter((task) => task.forecast_type === FORECAST_TYPE[kind]), [tasks, kind])
  const [taskId, setTaskId] = useState<number | null>(null)
  const [runs, setRuns] = useState<ForecastTaskRun[] | null>(null)
  const [runId, setRunId] = useState<number | null>(null)
  const [profile, setProfile] = useState<ForecastProfile | null>(null)
  const [creating, setCreating] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // The completed runs of the chosen forecast, newest first; the newest is preselected.
  useEffect(() => {
    setRuns(null)
    setRunId(null)
    setProfile(null)
    if (taskId === null) return
    let canceled = false
    listForecastTaskRuns(taskId, token)
      .then((rows) => {
        if (canceled) return
        const completed = rows
          .filter((run) => isCompleted(run) && (run.forecast_type == null || run.forecast_type === FORECAST_TYPE[kind]))
          .sort((a, b) => b.created_at.localeCompare(a.created_at))
        setRuns(completed)
        setRunId(completed[0]?.experiment_id ?? null)
      })
      .catch((err: unknown) => {
        if (canceled) return
        setRuns([])
        setError(err instanceof Error ? err.message : 'Could not load the forecast runs')
      })
    return () => {
      canceled = true
    }
  }, [taskId, token, kind])

  // The chosen run's values, checked against the profile format.
  useEffect(() => {
    setProfile(null)
    if (runId === null) return
    let canceled = false
    getExperimentResults(runId, token)
      .then((results) => {
        if (!canceled) setProfile(forecastToProfileCsv(normalizeForecastRows(results.forecastRows), kind))
      })
      .catch((err: unknown) => {
        if (!canceled) setProfile({ ok: false, reason: err instanceof Error ? err.message : 'Could not load the run results.' })
      })
    return () => {
      canceled = true
    }
  }, [runId, token, kind])

  async function createTask() {
    setCreating(true)
    setError(null)
    try {
      const task = await createForecastTask({ name: `${context} · ${NOUN[kind]} profile`, forecastType: FORECAST_TYPE[kind] }, token)
      onTaskCreated(task)
      setTaskId(task.id)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not create the forecast')
    } finally {
      setCreating(false)
    }
  }

  const task = options.find((t) => t.id === taskId)
  const run = runs?.find((r) => r.experiment_id === runId)

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center gap-2">
        <Select value={taskId === null ? '' : String(taskId)} onValueChange={(next) => setTaskId(Number(next))} disabled={tasks === null || options.length === 0}>
          <SelectTrigger aria-label={`${NOUN[kind]} forecast`} className="min-w-0 flex-1 text-xs">
            <SelectValue placeholder={tasks === null ? 'Loading…' : options.length ? 'Select a forecast' : 'No forecasts of this kind yet'} />
          </SelectTrigger>
          <SelectContent>
            {options.map((t) => (
              <SelectItem key={t.id} value={String(t.id)}>
                {t.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Button type="button" variant="outline" size="sm" className="shrink-0" disabled={creating || disabled} onClick={() => void createTask()}>
          New forecast
        </Button>
      </div>

      {task ? (
        runs === null ? (
          <div className="flex items-center gap-2">
            <Spinner variant="ring" size="xs" ariaLabel="Loading runs" />
            <Text size="xs" tone="muted">
              Loading runs…
            </Text>
          </div>
        ) : runs.length === 0 ? (
          <div className="flex items-center justify-between gap-3">
            <Text size="xs" tone="muted">
              No completed run yet.
            </Text>
            <Link href={`/forecasting/${task.id}`} external size="sm" className="shrink-0 text-xs">
              Open forecast
            </Link>
          </div>
        ) : (
          <>
            <div className="flex items-center gap-2">
              <Select value={runId === null ? '' : String(runId)} onValueChange={(next) => setRunId(Number(next))}>
                <SelectTrigger aria-label={`${NOUN[kind]} forecast run`} className="min-w-0 flex-1 text-xs">
                  <SelectValue placeholder="Select a run" />
                </SelectTrigger>
                <SelectContent>
                  {runs.map((r) => (
                    <SelectItem key={r.experiment_id} value={String(r.experiment_id)}>
                      {r.model_label} · {formatDateTime(r.completed_at ?? r.created_at)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <Button
                type="button"
                size="sm"
                className="shrink-0"
                disabled={disabled || profile?.ok !== true}
                onClick={() => {
                  if (profile?.ok && run) {
                    onImport(new File([profile.csv], `${task.name} · run ${run.experiment_id}.csv`, { type: 'text/csv' }))
                  }
                }}
              >
                Import
              </Button>
            </div>
            {profile === null ? (
              <Text size="xs" tone="muted">
                Checking the run&apos;s values…
              </Text>
            ) : profile.ok ? (
              <Text size="xs" tone="muted">
                {profile.hours.toLocaleString('en-US')} hourly values for {profile.year}, ready to import.
              </Text>
            ) : (
              <Text size="xs" tone="muted">
                Cannot import: {profile.reason}
              </Text>
            )}
          </>
        )
      ) : null}
      {error ? <Alert variant="danger" description={error} /> : null}
    </div>
  )
}
