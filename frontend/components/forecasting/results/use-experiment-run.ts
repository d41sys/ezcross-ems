'use client'

import { useCallback, useEffect, useState } from 'react'
import { useSession } from 'next-auth/react'
import {
  getExperiment,
  getExperimentDrift,
  getExperimentResults,
  type DriftReport,
  type Experiment,
  type ExperimentResults,
} from '@/lib/api/experiments'
import { apiStream } from '@/lib/api/sse'
import { listExplanations, triggerExplanation } from '@/lib/api/experiment-explanations'
import type { ExplanationArtifact } from '@/types/explanation-artifact'

export interface ExperimentRun {
  token: string
  experiment: Experiment | null
  /** Full results payload once completed (falls back to the one embedded in the experiment). */
  results: ExperimentResults | null
  drift: DriftReport | null
  explanations: ExplanationArtifact[]
  setExplanations: (explanations: ExplanationArtifact[]) => void
  error: string | null
  setError: (error: string | null) => void
  reloading: boolean
  reload: () => Promise<void>
  generatingExplanation: boolean
  explanationError: string | null
  generateExplanations: () => Promise<void>
}

/**
 * One experiment run, kept live while it is queued/running: server-sent progress ticks plus a
 * 1.5 s poll (whichever lands first), then results, drift report and explanation artifacts once it completes.
 * With `forecastTaskId`, a run that belongs to another task is reported as not found.
 */
export function useExperimentRun(id: number, forecastTaskId?: number): ExperimentRun {
  const { data: session } = useSession()
  const token = session?.user?.accessToken ?? ''
  const [experiment, setExperiment] = useState<Experiment | null>(null)
  const [fetchedResults, setFetchedResults] = useState<ExperimentResults | null>(null)
  const [drift, setDrift] = useState<DriftReport | null>(null)
  const [explanations, setExplanations] = useState<ExplanationArtifact[]>([])
  const [error, setError] = useState<string | null>(null)
  const [reloading, setReloading] = useState(false)
  const [generatingExplanation, setGeneratingExplanation] = useState(false)
  const [explanationError, setExplanationError] = useState<string | null>(null)

  useEffect(() => {
    if (!token) return
    let mounted = true
    const abort = new AbortController()
    let poll: number | null = null

    const stop = () => {
      if (poll) clearInterval(poll)
      poll = null
      abort.abort()
    }
    const refresh = () =>
      getExperiment(id, token)
        .then((exp) => {
          if (!mounted) return
          setExperiment(exp)
          if (exp.status === 'completed' || exp.status === 'failed' || exp.status === 'cancelled') stop()
        })
        .catch(() => null)

    const follow = () => {
      poll = window.setInterval(() => void refresh(), 1500)
      void (async () => {
        try {
          for await (const frame of await apiStream(`/api/v1/experiments/${id}/stream`, { token, signal: abort.signal })) {
            if (frame.event === 'done') {
              await refresh()
              return stop()
            }
            if (frame.event === 'message') void refresh()
          }
        } catch {
          // A failed or dropped stream falls back to the poll alone.
        }
        if (!abort.signal.aborted) void refresh()
      })()
    }

    getExperiment(id, token)
      .then((exp) => {
        if (!mounted) return
        if (forecastTaskId != null && exp.forecastTaskId !== forecastTaskId) {
          setExperiment(null)
          setError('Forecast run not found for this task.')
          return
        }
        setError(null)
        setExperiment(exp)
        if (exp.status === 'running' || exp.status === 'queued') follow()
      })
      .catch(() => {
        if (mounted) setError('Failed to load this run.')
      })

    return () => {
      mounted = false
      stop()
    }
  }, [forecastTaskId, id, token])

  const completed = experiment?.status === 'completed'
  const isForecast = experiment?.service === 'forecasting'

  useEffect(() => {
    if (!completed || !token) return
    let mounted = true
    void getExperimentResults(id, token).then((data) => mounted && setFetchedResults(data)).catch(() => null)
    void listExplanations(id, token).then((arts) => mounted && setExplanations(arts)).catch(() => null)
    if (isForecast) void getExperimentDrift(id, token).then((report) => mounted && setDrift(report)).catch(() => null)
    return () => {
      mounted = false
    }
  }, [completed, id, isForecast, token])

  const reload = useCallback(async () => {
    if (!token) return
    setReloading(true)
    try {
      setExperiment(await getExperiment(id, token))
      setError(null)
    } catch {
      setError('Failed to reload this run.')
    } finally {
      setReloading(false)
    }
  }, [id, token])

  const generateExplanations = useCallback(async () => {
    if (!token) return
    setGeneratingExplanation(true)
    setExplanationError(null)
    try {
      await triggerExplanation(id, token)
      setExplanations(await listExplanations(id, token))
    } catch {
      setExplanationError('Explanation generation failed. Please try again.')
    } finally {
      setGeneratingExplanation(false)
    }
  }, [id, token])

  return {
    token,
    experiment,
    results: fetchedResults ?? experiment?.results ?? null,
    drift,
    explanations,
    setExplanations,
    error,
    setError,
    reloading,
    reload,
    generatingExplanation,
    explanationError,
    generateExplanations,
  }
}
