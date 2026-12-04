'use client'

import { useEffect, useState } from 'react'
import { useSession } from 'next-auth/react'
import { DashboardPageShell } from '@/components/layout'
import { ForecastingOverview } from '@/components/forecasting/forecasting-overview'
import { listForecastTasks, type ForecastTask } from '@/lib/api/forecast-tasks'
import { Alert, AlertDescription } from '@/components/ui'
import Loading from './loading'

export default function ForecastingPage() {
  const { data: session } = useSession()
  const token = session?.user?.accessToken ?? ''

  const [tasks, setTasks] = useState<ForecastTask[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!token) return
    let cancelled = false
    listForecastTasks(undefined, token)
      .then((data) => {
        if (!cancelled) {
          setTasks(data)
          setError(null)
        }
      })
      .catch(() => {
        if (!cancelled) setError('Failed to load forecast tasks.')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [token])

  if (loading && tasks.length === 0) return <Loading />

  return (
    <DashboardPageShell>
      {error && (
        <Alert variant="danger" className="mb-4">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}
      <ForecastingOverview initialTasks={tasks} token={token} />
    </DashboardPageShell>
  )
}
