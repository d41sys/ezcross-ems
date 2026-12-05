'use client'

import { useState } from 'react'
import { PlayCircle } from '@/components/ui/solar-icons'
import {
  Alert,
  AlertDescription,
  Button,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  FieldLabel,
  Input,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Text,
} from '@/components/ui'
import { apiFetch, type Scenario } from '@/lib/api'
import { useFocusTrap } from '@/hooks/use-focus-trap'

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

export interface SimulationsFormDialogProps {
  envId: number
  scenarios: Scenario[]
  token: string
  onClose: () => void
  onCreated: () => void
}

export function SimulationsFormDialog({
  envId,
  scenarios,
  token,
  onClose,
  onCreated,
}: SimulationsFormDialogProps) {
  const [scenarioId, setScenarioId] = useState<string>('')
  const [pvFactor, setPvFactor] = useState('1.0')
  const [bessFactor, setBessFactor] = useState('1.0')
  const [horizonHours, setHorizonHours] = useState('24')
  const [simYear, setSimYear] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const focusTrapRef = useFocusTrap(true)

  async function getOrCreateScenario(): Promise<number> {
    if (scenarioId) return Number(scenarioId)
    const sc = await apiFetch<{ id: number }>(
      `/environments/${envId}/scenarios`,
      {
        method: 'POST',
        token,
        body: JSON.stringify({
          name: 'Default',
          strategy: 'SELF_CONSUMPTION',
        }),
      },
    )
    return sc.id
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setError('')
    setLoading(true)

    try {
      const scId = await getOrCreateScenario()

      const strategy = await apiFetch<Strategy>(
        `/scenarios/${scId}/strategies`,
        {
          method: 'POST',
          token,
          body: JSON.stringify({
            algorithm_type: 'RULE_BASED',
            scope: 'BUILDING',
            parameters: {
              pv_factor: Number(pvFactor),
              bess_factor: Number(bessFactor),
            },
          }),
        },
      )

      await apiFetch<Simulation>(
        `/strategies/${strategy.id}/simulations`,
        {
          method: 'POST',
          token,
          body: JSON.stringify({
            horizon_hours: Number(horizonHours),
            sim_year: simYear ? Number(simYear) : null,
            pv_factor: Number(pvFactor),
            bess_factor: Number(bessFactor),
          }),
        },
      )

      onCreated()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create experiment.')
      setLoading(false)
    }
  }

  return (
    <Dialog
      open
      onOpenChange={(isOpen) => {
        if (!isOpen) onClose()
      }}
    >
      <DialogContent ref={focusTrapRef} size="sm">
        <DialogHeader>
          <Text variant="eyebrow" tone="muted">
            Create
          </Text>
          <DialogTitle>New experiment</DialogTitle>
          <DialogDescription>
            Configure experiment parameters for energy system evaluation.
          </DialogDescription>
        </DialogHeader>

        <form id="simulation-form" onSubmit={handleSubmit}>
          <DialogBody className="flex flex-col gap-4">
            {scenarios.length > 0 && (
              <div className="flex flex-col gap-1.5">
                <FieldLabel htmlFor="simulation-scenario">
                  Scenario (optional)
                </FieldLabel>
                <Select
                  value={scenarioId || '__auto__'}
                  onValueChange={(value) =>
                    setScenarioId(value === '__auto__' ? '' : value)
                  }
                >
                  <SelectTrigger id="simulation-scenario" aria-label="Scenario">
                    <SelectValue placeholder="Auto-create scenario" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__auto__">Auto-create scenario</SelectItem>
                    {scenarios.map((s) => (
                      <SelectItem key={s.id} value={String(s.id)}>
                        {s.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            )}

            <div className="grid grid-cols-2 gap-3">
              <Input
                label="PV factor"
                type="number"
                min={0.1}
                max={10}
                step={0.1}
                unit="x"
                value={pvFactor}
                onChange={(e) => setPvFactor(e.target.value)}
                aria-label="PV factor"
              />
              <Input
                label="Battery factor"
                type="number"
                min={0.1}
                max={10}
                step={0.1}
                unit="x"
                value={bessFactor}
                onChange={(e) => setBessFactor(e.target.value)}
                aria-label="Battery factor"
              />
            </div>

            <div className="grid grid-cols-2 gap-3">
              <Input
                label="Horizon"
                type="number"
                min={1}
                max={8760}
                unit="h"
                value={horizonHours}
                onChange={(e) => setHorizonHours(e.target.value)}
                aria-label="Horizon hours"
              />
              <Input
                label="Year (optional)"
                type="number"
                min={2000}
                max={2100}
                placeholder="e.g. 2023"
                value={simYear}
                onChange={(e) => setSimYear(e.target.value)}
                aria-label="Year"
              />
            </div>

            {error && (
              <Alert variant="danger" role="alert">
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            )}
          </DialogBody>

          <DialogFooter className="mt-4">
            <Button
              type="button"
              onClick={onClose}
              variant="outline"
              disabled={loading}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              loading={loading}
              variant="default"
              aria-label="Run experiment"
            >
              {loading ? (
                'Queuing…'
              ) : (
                <>
                  <PlayCircle data-icon="inline-start" aria-hidden="true" />
                  Run experiment
                </>
              )}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
