'use client'

import { useEffect, useState } from 'react'
import { useSession } from 'next-auth/react'
import { ChartCard, Skeleton } from '@/components/ui'
import AccuracyChart from '@/components/experiments/accuracy-chart'
import ModelComparisonTable from '@/components/experiments/model-comparison-table'
import { getExperiments, type Experiment } from '@/lib/api/experiments'

export function ModelsClient() {
  const { data: session, status: sessionStatus } = useSession()
  const [latestExperiment, setLatestExperiment] = useState<Experiment | null>(null)
  const [loadedForToken, setLoadedForToken] = useState<string | null>(null)
  const token = session?.user?.accessToken
  const [loadFailed, setLoadFailed] = useState(false)
  const experimentLoading = sessionStatus === 'loading' || Boolean(token && loadedForToken !== token)

  useEffect(() => {
    if (sessionStatus === 'loading' || !token) return

    let active = true
    getExperiments(token)
      .then((experiments) => {
        if (!active) return
        const latest = [...experiments].sort((a, b) => b.createdAt.localeCompare(a.createdAt))[0] ?? null
        setLatestExperiment(latest)
        setLoadFailed(false)
        setLoadedForToken(token)
      })
      .catch(() => {
        if (!active) return
        setLatestExperiment(null)
        setLoadFailed(true)
        setLoadedForToken(token)
      })
    return () => {
      active = false
    }
  }, [sessionStatus, token])

  return (
    <div className="flex flex-col gap-4">
      {sessionStatus === 'loading' ? (
        <Skeleton className="h-64 w-full rounded-lg" aria-label="Loading model comparison" />
      ) : (
        <ModelComparisonTable token={token} />
      )}

      {latestExperiment && !experimentLoading ? (
        <AccuracyChart experimentId={latestExperiment.id} days={30} />
      ) : (
        <ChartCard
          title="Forecast accuracy over time"
          description="Daily SMAPE and MAE for the latest forecasting run"
          loading={experimentLoading}
          empty={loadFailed ? 'Your experiments could not be loaded' : 'Run a forecasting experiment to view real accuracy trends.'}
          height={384}
        />
      )}
    </div>
  )
}
