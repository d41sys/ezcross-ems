'use client'

/**
 * Optimization — real-data layer.
 *
 * Wraps lib/api/experiments for this feature: one list fetch (optimisation
 * runs only — forecasting lives in /forecasting) + per-id result fetches.
 * Derived helpers turn ExperimentResults into the shapes the screens render.
 */

import { useCallback, useEffect, useMemo, useState } from 'react'

import {
  getExperiments,
  getExperiment,
  getExperimentResults,
  type Experiment,
  type ExperimentResults,
  type ExperimentStatus,
} from '@/lib/api/experiments'
import { ApiError } from '@/lib/api/core'
import { getEnvironments } from '@/lib/api/environments'
import { formatCurrency, formatDuration, formatPercent, formatRelativeTime } from '@/lib/formatters'

export type { Experiment, ExperimentResults }

export interface DemoRun {
  id: number
  expId: string
  name: string
  service: string
  status: ExperimentStatus
  /** KPI headline for the list row */
  kpi: string
  kpiLabel: string
  when: string
  duration: string
  experiment: Experiment
}

function headlineKpi(e: Experiment): { v: string; label: string } {
  const m = e.results?.metrics ?? {}
  if (m.cost_saving != null) return { v: formatCurrency(m.cost_saving), label: 'cost saving' }
  if (m.peak_reduction_pct != null) return { v: formatPercent(m.peak_reduction_pct, 1), label: 'peak ↓' }
  if (m.self_sufficiency_pct != null) return { v: formatPercent(m.self_sufficiency_pct, 1), label: 'self-suff.' }
  return { v: '—', label: 'no results yet' }
}

function toDemoRun(e: Experiment): DemoRun {
  const k = headlineKpi(e)
  return {
    id: e.id,
    expId: `EXP-${e.id}`,
    name: e.name,
    service: e.service,
    status: e.status,
    kpi: k.v,
    kpiLabel: k.label,
    when: formatRelativeTime(e.completedAt ?? e.createdAt),
    duration: formatDuration(e.durationSec),
    experiment: e,
  }
}

/** Environment id -> name, fetched once; the experiments API only returns the id. */
function useEnvironmentNames(token: string): Map<number, string> {
  const [names, setNames] = useState<Map<number, string>>(() => new Map())
  useEffect(() => {
    if (!token) return
    let alive = true
    getEnvironments(token)
      .then((envs) => alive && setNames(new Map(envs.map((env) => [env.id, env.name]))))
      .catch(() => {}) // keep the "Environment N" fallback from the mapper
    return () => {
      alive = false
    }
  }, [token])
  return names
}

function named(e: Experiment, names: Map<number, string>): Experiment {
  const name = names.get(e.environmentId)
  return name ? { ...e, environmentName: name } : e
}

/** Hook: live optimisation runs for this workspace (forecasting runs are excluded). */
export function useDemoRuns(token: string) {
  const [experiments, setExperiments] = useState<Experiment[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(() => {
    if (!token) return
    getExperiments(token)
      .then((rows) => {
        setExperiments(rows)
        setError(null)
      })
      .catch(() => setError('Failed to load experiments.'))
      .finally(() => setLoading(false))
  }, [token])

  useEffect(() => {
    load()
    const iv = setInterval(load, 5000)
    return () => clearInterval(iv)
  }, [load])

  const names = useEnvironmentNames(token)
  const runs = useMemo(
    () => experiments.filter((e) => e.service === 'optimisation').map((e) => toDemoRun(named(e, names))),
    [experiments, names],
  )
  return { runs, loading, error, reload: load }
}

/** Hook: single experiment + its results (for the results route). */
export function useDemoExperiment(id: number | null, token: string) {
  const [experiment, setExperiment] = useState<Experiment | null>(null)
  const [results, setResults] = useState<ExperimentResults | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  /** The run is there, but its stored results could not be read. */
  const [resultsError, setResultsError] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    if (id == null || !token) {
      // Defer to a microtask so the effect body stays setState-free;
      // the guard branch only ever fires with no pending fetch.
      queueMicrotask(() => {
        setLoading(false)
        setError('No experiment id given.')
      })
      return
    }
    let alive = true
    let timer: ReturnType<typeof setTimeout> | null = null

    const tick = () => {
      setLoading(true)
      getExperiment(id, token)
        .then(async (exp) => {
          if (!alive) return
          setExperiment(exp)
          setError(null)
          if (exp.status === 'completed') {
            let loaded: ExperimentResults | null = null
            let failure: string | null = null
            try {
              loaded = await getExperimentResults(id, token)
            } catch (err) {
              // 409: the run stored no results. Anything else says nothing about what is stored.
              if (!(err instanceof ApiError && err.status === 409)) failure = 'The results of this run could not be loaded.'
            }
            if (!alive) return
            setResults(loaded)
            setResultsError(failure)
          } else {
            setResults(null)
            // Pending/running/failed-retry: poll until it settles.
            if (exp.status !== 'failed') {
              timer = setTimeout(tick, 3000)
            }
          }
        })
        .catch(() => {
          if (alive) setError('Failed to load this experiment.')
        })
        .finally(() => {
          if (alive) setLoading(false)
        })
    }

    tick()
    return () => {
      alive = false
      if (timer) clearTimeout(timer)
    }
  }, [id, token, attempt])

  const retry = useCallback(() => setAttempt((n) => n + 1), [])
  const names = useEnvironmentNames(token)
  const namedExperiment = useMemo(() => (experiment ? named(experiment, names) : null), [experiment, names])
  return { experiment: namedExperiment, results, loading, error, resultsError, retry }
}
