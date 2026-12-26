'use client'

import { useCallback, useEffect, useRef } from 'react'
import { useParams } from 'next/navigation'
import { DashboardPageShell, useHeaderState } from '@/components/layout'
import { Alert } from '@/components/ui'
import { ForecastRunView } from '@/components/forecasting/results/forecast-run-view'
import type { ForecastTask } from '@/lib/api/forecast-tasks'

export default function ForecastRunPage() {
  const params = useParams<{ taskId: string; runId: string }>()
  const runId = Number(params.runId)
  const header = useHeaderState()
  // The header setters change identity with every header update; keep the latest without refetching the task.
  const headerRef = useRef(header)
  useEffect(() => {
    headerRef.current = header
  })
  useEffect(() => () => headerRef.current.clearHeaderState(), [])

  const handleTaskLoaded = useCallback((task: ForecastTask) => {
    headerRef.current.setHeaderState({ parentTitle: task.name })
  }, [])

  // `/result/abc` names no run: asking the server for it would only bring back a validation error.
  if (!Number.isInteger(runId) || runId <= 0) {
    return (
      <DashboardPageShell>
        <Alert variant="danger" description="Forecast run not found." />
      </DashboardPageShell>
    )
  }

  return (
    <ForecastRunView
      runId={runId}
      forecastTaskId={Number(params.taskId)}
      onTaskLoaded={handleTaskLoaded}
    />
  )
}
