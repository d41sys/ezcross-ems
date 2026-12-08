'use client'

import { useEffect, useState } from 'react'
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
  // `/forecasting/abc` names no task: fetching nothing would leave the skeleton up forever.
  const isTaskId = Number.isInteger(taskId) && taskId > 0
  const { data: session } = useSession()
  const token = session?.user?.accessToken ?? ''

  const [task, setTask] = useState<ForecastTask | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!token || !isTaskId) return
    let cancelled = false
    getForecastTask(taskId, token)
      .then((data) => {
        if (!cancelled) {
          setTask(data)
          setError(null)
        }
      })
      .catch(() => {
        if (!cancelled) setError(`Failed to load forecast task #${taskId}.`)
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [isTaskId, taskId, token])

  if (loading && isTaskId) return <Loading />

  if (!isTaskId || error || !task) {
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
