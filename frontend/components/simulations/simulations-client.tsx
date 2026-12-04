'use client'

import { useState, useEffect, useMemo, useCallback } from 'react'
import { useRouter } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { PlayCircle, Plus } from '@/components/ui/solar-icons'
import { DashboardPageShell } from '@/components/layout'
import { Badge, Button, PageHeader, Text } from '@/components/ui'
import { SimulationsTable, type SimulationRecord } from './simulations-table'
import { SimulationsFormDialog } from './simulations-form-dialog'
import { apiFetch, type Scenario } from '@/lib/api'

const STATUS_ORDER = ['completed', 'running', 'pending', 'failed'] as const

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

        const flat: FlatSimulation[] = []
        for (const scenario of scenariosResponse) {
          try {
            const strategies = await apiFetch<Strategy[]>(
              `/scenarios/${scenario.id}/strategies`,
              { token },
            )
            for (const strat of strategies) {
              const stratSims = await apiFetch<Simulation[]>(
                `/strategies/${strat.id}/simulations`,
                { token },
              )
              for (const sim of stratSims) {
                flat.push({
                  ...sim,
                  scenario_name: scenario.name,
                  scenario_id: scenario.id,
                })
              }
            }
          } catch {
            // skip scenarios with no strategies
          }
        }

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
      selfConsumption: s.kpis?.self_consumption_rate ?? null,
      selfSufficiency: s.kpis?.self_sufficiency_rate ?? null,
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

  return (
    <DashboardPageShell>
      <PageHeader
        titleAs="h2"
        size="sm"
        icon={<PlayCircle aria-hidden="true" />}
        title="Experiments"
        description="Evaluate PV and battery sizing across this environment's scenarios."
        back={simulationId === undefined ? undefined : { href: `/environments/${envId}/simulations`, label: 'All experiments' }}
        actions={
          <Button onClick={() => setShowModal(true)}>
            <Plus data-icon="inline-start" aria-hidden="true" />
            New experiment
          </Button>
        }
      >
        {sims.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5">
            <Text mono size="sm" tone="soft">
              {sims.length} runs · {scenarios.length} scenarios
            </Text>
            {STATUS_ORDER.filter((s) => statusBreakdown[s]).map((s) => (
              <Badge key={s} status={s} size="sm">{`${statusBreakdown[s]} ${s}`}</Badge>
            ))}
          </div>
        )}
      </PageHeader>

      <SimulationsTable
        simulations={records}
        loading={loading}
        emptyTitle={simulationId === undefined ? undefined : 'Experiment not found'}
        emptyDescription={simulationId === undefined ? 'Run your first experiment to see self-consumption and self-sufficiency KPIs.' : 'This experiment is not available in this environment.'}
        onNewSimulation={simulationId === undefined && records.length === 0 ? () => setShowModal(true) : undefined}
      />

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
    </DashboardPageShell>
  )
}
