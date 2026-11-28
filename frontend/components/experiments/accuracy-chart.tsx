'use client'

import { useEffect, useMemo, useState } from 'react'
import { useSession } from 'next-auth/react'
import { ChartCard } from '@/components/ui'
import { EnergyTimeSeriesChart, type EnergyTimeSeriesSeries } from '@/components/charts/energy-time-series-chart'
import { getAccuracyTimeSeries, type AccuracyTimeSeriesPoint } from '@/lib/api/models'

export interface AccuracyChartProps {
  experimentId: number
  modelId?: string
  days?: number
}

function downsample(data: AccuracyTimeSeriesPoint[], targetPoints: number): AccuracyTimeSeriesPoint[] {
  if (data.length <= targetPoints) return data
  const step = Math.ceil(data.length / targetPoints)
  return data.filter((_, index) => index % step === 0)
}

export default function AccuracyChart({
  experimentId,
  modelId,
  days = 30,
}: AccuracyChartProps) {
  const { data: session, status: sessionStatus } = useSession()
  const [data, setData] = useState<AccuracyTimeSeriesPoint[]>([])
  const [error, setError] = useState<string | null>(null)
  const token = session?.user?.accessToken
  const requestKey = `${experimentId}:${modelId ?? ''}:${days}:${token ?? ''}`
  const [loadedKey, setLoadedKey] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    if (sessionStatus === 'loading' || !token) return

    getAccuracyTimeSeries(experimentId, { days, modelId, token })
      .then((points) => {
        if (!active) return
        setData(points)
        setError(null)
        setLoadedKey(requestKey)
      })
      .catch((err: unknown) => {
        if (!active) return
        setError(err instanceof Error ? err.message : 'Unable to load forecast accuracy.')
        setLoadedKey(requestKey)
      })

    return () => {
      active = false
    }
  }, [days, experimentId, modelId, requestKey, sessionStatus, token])

  const downsampledData = useMemo(() => downsample(data, 100), [data])
  const loading = sessionStatus === 'loading' || Boolean(token && loadedKey !== requestKey)
  const authError = sessionStatus !== 'loading' && !token
  const isEmpty = !loading && !error && !authError && (downsampledData.length === 0 || downsampledData.every((point) => point.count === 0))

  const description = `Daily SMAPE and MAE for the last ${days} days${modelId ? ` (${modelId})` : ''}`

  const labels = useMemo(
    () => downsampledData.map((point) =>
      new Date(point.date).toLocaleDateString('en-GB', { weekday: 'short', day: '2-digit', month: 'short' }),
    ),
    [downsampledData],
  )
  const series = useMemo<EnergyTimeSeriesSeries[]>(() => [
    {
      id: 'smape',
      label: 'SMAPE',
      unit: '%',
      axis: 'state',
      color: 'var(--series-cat-3)',
      fillOpacity: 0,
      values: downsampledData.map((point) => point.smape ?? Number.NaN),
    },
    {
      id: 'mae',
      label: 'MAE',
      unit: 'kW',
      axis: 'power',
      color: 'var(--series-cat-1)',
      values: downsampledData.map((point) => point.mae ?? Number.NaN),
    },
  ], [downsampledData])

  return (
    <ChartCard
      title="Forecast Accuracy Over Time"
      description={description}
      loading={loading}
      error={authError ? 'Sign in to view forecast accuracy.' : (error ?? undefined)}
      empty={isEmpty ? 'No accuracy data available for this period.' : undefined}
      height={384}
    >
      <EnergyTimeSeriesChart labels={labels} series={series} className="h-full min-h-0 flex-1 rounded-token-lg border-0 bg-transparent p-0" />
    </ChartCard>
  )
}
