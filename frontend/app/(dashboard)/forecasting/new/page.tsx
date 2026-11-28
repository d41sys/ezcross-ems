'use client'

import { useEffect, useRef, useState } from 'react'
import { useRouter } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { DashboardPageShell } from '@/components/layout'
import { PlaygroundLoading } from '@/components/forecasting/playground-loading'
import { createForecastTask } from '@/lib/api/forecast-tasks'

/**
 * "New forecast" creates a draft task straight away and opens it as /forecasting/<id>, so the
 * playground (profile, runs, schedule) always has a real address to come back to.
 */
export default function NewForecastPage() {
  const { data: session } = useSession()
  const token = session?.user?.accessToken ?? ''
  const router = useRouter()
  const started = useRef(false)
  const [error, setError] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    // One draft per visit, also under StrictMode's double effect run.
    if (!token || started.current) return
    started.current = true
    createForecastTask({ name: 'Untitled forecast', forecastType: 'electric_demand' }, token)
      .then((task) => router.replace(`/forecasting/${task.id}`))
      .catch((err: unknown) => {
        started.current = false
        setError(err instanceof Error ? err.message : 'The forecast service did not answer.')
      })
  }, [token, router, attempt])

  return (
    <DashboardPageShell>
      <PlaygroundLoading
        error={error}
        onRetry={() => {
          setError(null)
          setAttempt((n) => n + 1)
        }}
      />
    </DashboardPageShell>
  )
}
