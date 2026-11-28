'use client'

import { useCallback, useEffect, useState } from 'react'
import { useParams } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { DashboardPageShell } from '@/components/layout'
import { ForecastingWorkbench } from '@/components/forecasting/forecasting-workbench'
import Loading from './loading'
import { getForecastTask, type ForecastTask } from '@/lib/api/forecast-tasks'
import { Alert, AlertDescription } from '@/components/ui'

export default function EditForecastPage() {
  const params = useParams()
  const taskId = Number(params?.taskId)
  const { data: session } = useSession()
  const token = session?.user?.accessToken ?? ''

  const [task, setTask] = useState<ForecastTask | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const fetchTask = useCallback(async () => {
    if (!token || !taskId) return
    try {
      setLoading(true)
      const data = await getForecastTask(taskId, token)
      setTask(data)
    } catch {
      setError(`Failed to load forecast task #${taskId}.`)
    } finally {
      setLoading(false)
    }
  }, [taskId, token])

  useEffect(() => {
    void fetchTask()
  }, [fetchTask])

  if (loading) return <Loading />

  if (error || !task) {
    return (
      <DashboardPageShell>
        <Alert variant="danger">
          <AlertDescription>{error || 'Forecast task not found.'}</AlertDescription>
        </Alert>
      </DashboardPageShell>
    )
  }

  return (
    <DashboardPageShell>
      <ForecastingWorkbench initialTask={task} token={token} />
    </DashboardPageShell>
  )
}
