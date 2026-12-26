'use client'

import { useCallback, useEffect, useState } from 'react'
import { useSession } from 'next-auth/react'
import {
  getExperiment,
  getExperimentDrift,
  getExperimentResults,
  streamExperimentEvents,
  type DriftReport,
  type Experiment,
  type ExperimentResults,
} from '@/lib/api/experiments'
import { listExplanations, triggerExplanation } from '@/lib/api/experiment-explanations'
import type { ExplanationArtifact } from '@/types/explanation-artifact'

export interface ExperimentRun {
  token: string
  experiment: Experiment | null
  /** Full results payload once completed (falls back to the one embedded in the experiment). */
  results: ExperimentResults | null
  drift: DriftReport | null
  driftFailed: boolean
  explanations: ExplanationArtifact[]
  /** The list could not be read, so an empty `explanations` does not mean there are none. */
  explanationsFailed: boolean
  setExplanations: (explanations: ExplanationArtifact[]) => void
  error: string | null
  setError: (error: string | null) => void
  resultsError: string | null
  retryResults: () => void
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
  const [driftFailed, setDriftFailed] = useState(false)
  const [explanations, setExplanationRows] = useState<ExplanationArtifact[]>([])
  const [explanationsFailed, setExplanationsFailed] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [resultsError, setResultsError] = useState<string | null>(null)
  const [resultsAttempt, setResultsAttempt] = useState(0)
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
          for await (const frame of await streamExperimentEvents(id, token, abort.signal)) {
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
    void getExperimentResults(id, token)
      .then((data) => {
        if (!mounted) return
        setFetchedResults(data)
        setResultsError(null)
      })
      .catch((err: unknown) => {
        if (!mounted) return
        setResultsError(
          err instanceof Error && err.message ? err.message : 'Failed to load experiment results.',
        )
      })
    return () => {
      mounted = false
    }
  }, [completed, id, token, resultsAttempt])

  const setExplanations = useCallback((rows: ExplanationArtifact[]) => {
    setExplanationRows(rows)
    setExplanationsFailed(false)
  }, [])

  useEffect(() => {
    if (!completed || !token) return
    let mounted = true
    void listExplanations(id, token)
      .then((arts) => mounted && setExplanations(arts))
      .catch(() => mounted && setExplanationsFailed(true))
    if (isForecast) {
      void getExperimentDrift(id, token)
        .then((report) => {
          if (!mounted) return
          setDrift(report)
          setDriftFailed(false)
        })
        .catch(() => mounted && setDriftFailed(true))
    }
    return () => {
      mounted = false
    }
  }, [completed, id, isForecast, setExplanations, token])

  const retryResults = useCallback(() => {
    setResultsError(null)
    setResultsAttempt((n) => n + 1)
  }, [])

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
  }, [id, setExplanations, token])

  return {
    token,
    experiment,
    results: fetchedResults ?? experiment?.results ?? null,
    drift,
    driftFailed,
    explanations,
    explanationsFailed,
    setExplanations,
    error,
    setError,
    resultsError,
    retryResults,
    reloading,
    reload,
    generatingExplanation,
    explanationError,
    generateExplanations,
  }
}
