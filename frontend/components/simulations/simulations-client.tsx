'use client'

import { useState, useEffect, useMemo, useCallback } from 'react'
import { useRouter } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { AlertCircle, CheckCircle2, Loader, PlayCircle, Plus } from '@/components/ui/solar-icons'
import { Button, PageHeader } from '@/components/ui'
import { SimulationsTable, type SimulationRecord } from './simulations-table'
import { SimulationsFormDialog } from './simulations-form-dialog'
import { apiFetch, type Scenario } from '@/lib/api'

interface Strategy {
  id: number
  scenario_id: number
  algorithm_type: string
  scope: string
}

interface Simulation {
  id: number
  strategy_id: number
  status: 'PENDING' | 'RUNNING' | 'COMPLETED' | 'FAILED'
  pv_factor: number
  bess_factor: number
  horizon_hours: number
  sim_year: number | null
  kpis: Record<string, number> | null
  error_message: string | null
  created_at: string
}

interface FlatSimulation extends Simulation {
  scenario_name: string
  scenario_id: number
}

export function SimulationsClient({ envId, simulationId }: { envId: number; simulationId?: string }) {
  const { data: session, status } = useSession()
  const router = useRouter()
  const token = session?.user?.accessToken ?? ''

  const [scenarios, setScenarios] = useState<Scenario[]>([])
  const [sims, setSims] = useState<FlatSimulation[]>([])
  const [loading, setLoading] = useState(true)
  const [showModal, setShowModal] = useState(false)

  const [reloadKey, setReloadKey] = useState(0)
  const loadData = useCallback(() => {
    setReloadKey((k) => k + 1)
  }, [])

  useEffect(() => {
    if (status === 'loading') return
    if (status === 'unauthenticated') {
      router.push('/auth/login')
      return
    }
    if (!token) return

    let cancelled = false
    ;(async () => {
      try {
        const scenariosResponse = await apiFetch<Scenario[]>(
          `/environments/${envId}/scenarios`,
          { token },
        )

        const perScenario = await Promise.all(
          scenariosResponse.map(async (scenario): Promise<FlatSimulation[]> => {
            try {
              const strategies = await apiFetch<Strategy[]>(
                `/scenarios/${scenario.id}/strategies`,
                { token },
              )
              const perStrategy = await Promise.all(
                strategies.map(async (strat): Promise<FlatSimulation[]> => {
                  const stratSims = await apiFetch<Simulation[]>(
                    `/strategies/${strat.id}/simulations`,
                    { token },
                  )
                  return stratSims.map((sim) => ({
                    ...sim,
                    scenario_name: scenario.name,
                    scenario_id: scenario.id,
                  }))
                }),
              )
              return perStrategy.flat()
            } catch {
              // skip scenarios with no strategies
              return []
            }
          }),
        )
        const flat = perScenario.flat()

        if (cancelled) return
        setScenarios(scenariosResponse)
        setSims(
          flat.sort(
            (a, b) =>
              new Date(b.created_at).getTime() -
              new Date(a.created_at).getTime(),
          ),
        )
      } catch {
        // Non-critical loading failure
      } finally {
        if (!cancelled) setLoading(false)
      }
    })()

    return () => {
      cancelled = true
    }
  }, [envId, router, status, token, reloadKey])

  const records: SimulationRecord[] = useMemo(() => {
    const visible = simulationId === undefined ? sims : sims.filter((sim) => String(sim.id) === simulationId)
    return visible.map((s) => ({
      id: s.id,
      name: s.scenario_name,
      status: s.status,
      pvFactor: s.pv_factor,
      bessFactor: s.bess_factor,
      horizonHours: s.horizon_hours,
      // Simulation KPIs are stored as percentages (0–100); the table takes fractions.
      selfConsumption: s.kpis?.self_consumption_pct != null ? s.kpis.self_consumption_pct / 100 : null,
      selfSufficiency: s.kpis?.self_sufficiency_pct != null ? s.kpis.self_sufficiency_pct / 100 : null,
      createdAt: s.created_at,
      errorMessage: s.error_message,
      viewHref: simulationId === undefined && s.status === 'COMPLETED' ? `/environments/${envId}/visualization` : null,
    }))
  }, [sims, envId, simulationId])

  const statusBreakdown = useMemo(() => {
    return sims.reduce<Record<string, number>>((acc, sim) => {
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
            description="Evaluate PV and battery sizing across this environment's scenarios."
            back={simulationId === undefined ? undefined : { href: `/environments/${envId}/simulations`, label: 'All experiments' }}
            actions={
              <Button size="sm" className="h-8 gap-1.5 rounded-[7px] px-3 text-xs [&_svg]:size-3.5" onClick={() => setShowModal(true)}>
                <Plus aria-hidden="true" />
                New experiment
              </Button>
            }
            stats={[
              { label: 'Total runs', value: loading ? '–' : sims.length, sublabel: `${scenarios.length} scenario${scenarios.length === 1 ? '' : 's'}`, icon: <PlayCircle />, tone: 'blue' },
              { label: 'Completed', value: loading ? '–' : completedCount, sublabel: 'Ready to inspect', icon: <CheckCircle2 />, tone: 'success' },
              { label: 'In progress', value: loading ? '–' : inProgressCount, sublabel: 'Pending or running', icon: <Loader />, tone: 'warning' },
              { label: 'Failed', value: loading ? '–' : failedCount, sublabel: 'Check run logs', icon: <AlertCircle />, tone: 'danger' },
            ]}
          />
        </div>

        <section className="overflow-hidden rounded-xl border border-(--border-default) bg-(--surface-bg) p-3.5 shadow-none">
          <SimulationsTable
            simulations={records}
            loading={loading}
            emptyTitle={simulationId === undefined ? undefined : 'Experiment not found'}
            emptyDescription={simulationId === undefined ? 'Run your first experiment to see self-consumption and self-sufficiency KPIs.' : 'This experiment is not available in this environment.'}
            onNewSimulation={simulationId === undefined && records.length === 0 ? () => setShowModal(true) : undefined}
          />
        </section>

        {showModal && (
          <SimulationsFormDialog
            envId={envId}
            scenarios={scenarios}
            token={token}
            onClose={() => setShowModal(false)}
            onCreated={() => {
              setShowModal(false)
              setLoading(true)
              void loadData()
            }}
          />
        )}
      </div>
    </div>
  )
}
