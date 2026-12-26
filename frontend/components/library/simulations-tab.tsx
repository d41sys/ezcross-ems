'use client'

import { useState, useEffect, useMemo } from 'react'
import {
  getLibrarySimulations,
  type SimulationRunLibraryRead,
} from '@/lib/api'
import {
  SimulationsTable,
  type SimulationRecord,
} from '@/components/simulations/simulations-table'
import { Alert } from '@/components/ui'

export interface SimulationsTabProps {
  token: string
  workspaceId: number
}

export function SimulationsTab({ token, workspaceId }: SimulationsTabProps) {
  const [simulations, setSimulations] = useState<SimulationRunLibraryRead[]>([])
  const [loading, setLoading] = useState(true)
  const [loadFailed, setLoadFailed] = useState(false)

  useEffect(() => {
    let active = true
    void (async () => {
      setLoading(true)
      setLoadFailed(false)
      try {
        const result = await getLibrarySimulations(token, workspaceId)
        if (active) setSimulations(result)
      } catch {
        if (active) setLoadFailed(true)
      } finally {
        if (active) setLoading(false)
      }
    })()
    return () => {
      active = false
    }
  }, [token, workspaceId])

  const records: SimulationRecord[] = useMemo(() => {
    return simulations.map((sim) => ({
      id: sim.id,
      name: sim.environment_name,
      status: sim.status,
      algorithm: sim.algorithm,
      createdAt: sim.created_at,
      completedAt: sim.completed_at,
      // Library rows are environment runs: open that run in its environment's monitoring view.
      viewHref: `/environments/${sim.environment_id}/visualization?run_id=${sim.id}`,
    }))
  }, [simulations])

  if (loadFailed) return <Alert variant="danger" description="Failed to load experiments." />

  return (
    <SimulationsTable
      simulations={records}
      loading={loading}
      emptyTitle="No experiments found"
      emptyDescription="Completed experiment runs will appear here once they are associated with this workspace."
    />
  )
}
