'use client'

import { useEffect, useState } from 'react'
import { useSession } from 'next-auth/react'

import { getRunBatteryFlows, type BatteryFlows } from '@/lib/api'
import type { HourlyRunSource } from '@/lib/simulation-hourly'

export interface BatteryFlowsState {
  /** Null until loaded, and after an error. */
  data: BatteryFlows | null
  loading: boolean
  failed: boolean
  retry: () => void
}

/** Loads one stored result's battery flows while `enabled`; a loaded result is kept when it is switched off and on. */
export function useBatteryFlows(source: HourlyRunSource | null, enabled: boolean): BatteryFlowsState {
  const { data: session } = useSession()
  const token = session?.user?.accessToken
  const [result, setResult] = useState<{ key: string; data: BatteryFlows | null } | null>(null)
  const { environmentId, runId, simulationId } = source ?? {}
  const key = enabled && token && source ? `${environmentId}:${runId}:${simulationId}` : null
  const current = result?.key === key ? result : null
  const loading = key != null && current == null

  useEffect(() => {
    if (!loading || !token || environmentId == null || runId == null || simulationId == null) return
    let active = true
    getRunBatteryFlows(token, environmentId, runId, simulationId).then(
      (data) => { if (active) setResult({ key, data }) },
      () => { if (active) setResult({ key, data: null }) },
    )
    return () => { active = false }
  }, [environmentId, key, loading, runId, simulationId, token])

  return {
    data: current?.data ?? null,
    loading,
    failed: current != null && current.data == null,
    retry: () => setResult(null),
  }
}
