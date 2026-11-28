'use client'

import { useCallback, useEffect, useRef } from 'react'
import { useParams } from 'next/navigation'
import { useHeaderState } from '@/components/layout'
import { ForecastRunView } from '@/components/forecasting/results/forecast-run-view'
import type { ForecastTask } from '@/lib/api/forecast-tasks'

export default function ForecastRunPage() {
  const params = useParams<{ taskId: string; runId: string }>()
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

  return (
    <ForecastRunView
      runId={Number(params.runId)}
      forecastTaskId={Number(params.taskId)}
      onTaskLoaded={handleTaskLoaded}
    />
  )
}
