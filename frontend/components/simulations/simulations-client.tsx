'use client'

import { useState, useEffect, useMemo } from 'react'
import { useRouter } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { AlertCircle, CheckCircle2, Loader, PlayCircle, Plus } from '@/components/ui/solar-icons'
import { Alert, Button, PageHeader } from '@/components/ui'
import { SimulationsTable, type SimulationRecord } from './simulations-table'
import { SimulationsFormDialog } from './simulations-form-dialog'
import { listEnvironmentSimulations } from '@/lib/api'
import type { EnvironmentSimulationResponse } from '@/lib/api/generated/contract'

const POLL_MS = 2000

const isInProgress = (sim: EnvironmentSimulationResponse) => sim.status === 'PENDING' || sim.status === 'RUNNING'

/** A KPI stored as a percentage (0–100), as the fraction the table takes. */
function kpiFraction(sim: EnvironmentSimulationResponse, key: string): number | null {
  const value = sim.kpis?.[key]
  return typeof value === 'number' ? value / 100 : null
}

export function SimulationsClient({ envId, simulationId }: { envId: number; simulationId?: string }) {
  const { data: session, status } = useSession()
  const router = useRouter()
  const token = session?.user?.accessToken ?? ''

  const [sims, setSims] = useState<EnvironmentSimulationResponse[] | null>(null)
  const [error, setError] = useState('')
  const [showModal, setShowModal] = useState(false)

  const [reloadKey, setReloadKey] = useState(0)
  const reload = () => setReloadKey((k) => k + 1)

  useEffect(() => {
    if (status === 'loading') return
    if (status === 'unauthenticated') {
      router.push('/auth/login')
      return
    }
    if (!token) return

    let cancelled = false
    let timer: number | undefined
    let follow = false
    const load = async () => {
      try {
        const next = await listEnvironmentSimulations(token, envId)
        if (cancelled) return
        setSims(next)
        setError('')
        follow = next.some(isInProgress)
      } catch (err) {
        if (cancelled) return
        setError(err instanceof Error ? err.message : 'The experiments could not be loaded.')
      }
      // Runs in progress are followed until they end, also past a failed request.
      if (follow) timer = window.setTimeout(() => void load(), POLL_MS)
    }
    void load()

    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [envId, router, status, token, reloadKey])

  const loading = sims === null && !error

  const records: SimulationRecord[] = useMemo(() => {
    const all = sims ?? []
    const visible = simulationId === undefined ? all : all.filter((sim) => String(sim.id) === simulationId)
    return visible.map((s) => ({
      id: s.id,
      name: s.name,
      buildingName: s.building_name ?? s.lec_name,
      status: s.status,
      pvFactor: s.pv_factor,
      bessFactor: s.bess_factor,
      horizonHours: s.horizon_hours,
      selfConsumption: kpiFraction(s, 'self_consumption_pct'),
      selfSufficiency: kpiFraction(s, 'self_sufficiency_pct'),
      createdAt: s.created_at,
      errorMessage: s.error_message,
      viewHref: simulationId === undefined && s.status === 'COMPLETED' ? `/environments/${envId}/visualization` : null,
    }))
  }, [sims, envId, simulationId])

  const statusBreakdown = useMemo(() => {
    return (sims ?? []).reduce<Record<string, number>>((acc, sim) => {
      const key = sim.status.toLowerCase()
      acc[key] = (acc[key] ?? 0) + 1
      return acc
    }, {})
  }, [sims])

  const completedCount = statusBreakdown.completed ?? 0
  const inProgressCount = (statusBreakdown.running ?? 0) + (statusBreakdown.pending ?? 0)
  const failedCount = statusBreakdown.failed ?? 0

  return (
    <div className="look-grid min-h-full bg-(--surface-canvas) p-2.5">
      <div className="flex w-full flex-col gap-3">
        <div className="rounded-xl border border-(--border-default) bg-(--surface-bg) px-4 py-3.5 shadow-none">
          <PageHeader
            titleAs="h2"
            size="sm"
            title="Experiments"
            description="Evaluate PV and battery sizing for the buildings of this environment."
            back={simulationId === undefined ? undefined : { href: `/environments/${envId}/simulations`, label: 'All experiments' }}
            actions={
              <Button size="sm" onClick={() => setShowModal(true)}>
                <Plus aria-hidden="true" />
                New experiment
              </Button>
            }
            stats={[
              { label: 'Total runs', value: sims?.length ?? '–', sublabel: 'In this environment', icon: <PlayCircle />, tone: 'blue' },
              { label: 'Completed', value: sims ? completedCount : '–', sublabel: 'Ready to inspect', icon: <CheckCircle2 />, tone: 'success' },
              { label: 'In progress', value: sims ? inProgressCount : '–', sublabel: 'Pending or running', icon: <Loader />, tone: 'warning' },
              { label: 'Failed', value: sims ? failedCount : '–', sublabel: 'Check run logs', icon: <AlertCircle />, tone: 'danger' },
            ]}
          />
        </div>

        <section className="overflow-hidden rounded-xl border border-(--border-default) bg-(--surface-bg) p-3.5 shadow-none">
          {error && (
            <Alert
              variant="danger"
              className={sims ? 'mb-3' : undefined}
              title="Experiments could not be loaded"
              description={error}
              action={<Button size="sm" variant="outline" onClick={reload}>Try again</Button>}
            />
          )}
          {(sims || loading) && (
            <SimulationsTable
              simulations={records}
              loading={loading}
              emptyTitle={simulationId === undefined ? undefined : 'Experiment not found'}
              emptyDescription={simulationId === undefined ? 'Run your first experiment to see self-consumption and self-sufficiency KPIs.' : 'This experiment is not available in this environment.'}
              onNewSimulation={simulationId === undefined && records.length === 0 ? () => setShowModal(true) : undefined}
            />
          )}
        </section>

        {showModal && (
          <SimulationsFormDialog
            envId={envId}
            token={token}
            onClose={() => setShowModal(false)}
            onCreated={() => {
              setShowModal(false)
              reload()
              // The new experiment is not in the view of a single one.
              if (simulationId !== undefined) router.push(`/environments/${envId}/simulations`)
            }}
          />
        )}
      </div>
    </div>
  )
}
