'use client'

import { useEffect, useState } from 'react'
import { useParams, useRouter } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { Alert } from '@/components/ui'
import { ResultsLoadingShell } from '@/components/layout'
import { ForecastRunView } from '@/components/forecasting/results/forecast-run-view'
import { getExperiment } from '@/lib/api/experiments'

/**
 * Legacy `/experiments/:id/results` links: optimisation runs and task-owned forecast runs move to
 * their own pages; stand-alone forecast experiments render the forecast run view here.
 */
export default function ExperimentResultsPage() {
  const params = useParams<{ id: string }>()
  const id = Number(params.id)
  const router = useRouter()
  const { data: session } = useSession()
  const token = session?.user?.accessToken ?? ''
  const [state, setState] = useState<'resolving' | 'forecast' | 'error'>('resolving')

  useEffect(() => {
    if (!token) return
    let mounted = true
    getExperiment(id, token)
      .then((exp) => {
        if (!mounted) return
        if (exp.service === 'optimisation') router.replace(`/optimization/run/${id}`)
        else if (exp.forecastTaskId != null) router.replace(`/forecasting/${exp.forecastTaskId}/result/${id}`)
        else setState('forecast')
      })
      .catch(() => mounted && setState('error'))
    return () => {
      mounted = false
    }
  }, [id, router, token])

  if (state === 'forecast') {
    return <ForecastRunView runId={id} fallbackBack={{ href: '/forecasting', label: 'Forecasting' }} />
  }
  if (state === 'error') {
    return (
      <div className="look-grid min-h-full bg-(--surface-canvas) p-2.5">
        <div className="flex w-full flex-col gap-3">
          <Alert variant="danger" description="Failed to load this run." />
        </div>
      </div>
    )
  }
  return <ResultsLoadingShell label="Loading run" back={{ href: '/forecasting', label: 'Forecasting' }} />
}
