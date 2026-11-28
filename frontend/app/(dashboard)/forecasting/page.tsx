'use client'

import { useCallback, useEffect, useState } from 'react'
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

  const fetchTasks = useCallback(async () => {
    if (!token) return
    try {
      setLoading(true)
      const data = await listForecastTasks(undefined, token)
      setTasks(data)
    } catch {
      setError('Failed to load forecast tasks.')
    } finally {
      setLoading(false)
    }
  }, [token])

  useEffect(() => {
    void fetchTasks()
  }, [fetchTasks])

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
