'use client'

import { useState } from 'react'
import { FlaskConical, PlayCircle } from '@/components/ui/solar-icons'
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
  Field,
  FieldLabel,
  Input,
  InputGroup,
  InputGroupAddon,
  InputGroupInput,
  InputGroupText,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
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
        if (!isOpen && !loading) onClose()
      }}
    >
      <DialogContent ref={focusTrapRef} size="md">
        <DialogHeader icon={<FlaskConical />}>
          <DialogTitle>New experiment</DialogTitle>
          <DialogDescription>
            Configure experiment parameters for energy system evaluation.
          </DialogDescription>
        </DialogHeader>

        <form id="simulation-form" onSubmit={handleSubmit} className="flex min-h-0 flex-1 flex-col">
          <DialogBody className="flex flex-col gap-3.5">
            {scenarios.length > 0 && (
              <Field className="gap-1.5">
                <FieldLabel htmlFor="simulation-scenario" className="text-xs font-medium text-(--text-soft)">
                  Scenario (optional)
                </FieldLabel>
                <Select
                  value={scenarioId || '__auto__'}
                  onValueChange={(value) =>
                    setScenarioId(value === '__auto__' ? '' : value)
                  }
                >
                  <SelectTrigger id="simulation-scenario" aria-label="Scenario" className="text-xs">
                    <SelectValue placeholder="Auto-create scenario" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__auto__" className="text-xs">Auto-create scenario</SelectItem>
                    {scenarios.map((s) => (
                      <SelectItem key={s.id} value={String(s.id)} className="text-xs">
                        {s.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
            )}

            <div className="grid grid-cols-2 gap-3 rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-3.5">
              <Field className="gap-1.5">
                <FieldLabel htmlFor="sim-pv-factor" className="text-xs font-medium text-(--text-soft)">
                  PV factor
                </FieldLabel>
                <InputGroup>
                  <InputGroupInput
                    id="sim-pv-factor"
                    type="number"
                    min={0.1}
                    max={10}
                    step={0.1}
                    value={pvFactor}
                    onChange={(e) => setPvFactor(e.target.value)}
                    aria-label="PV factor"
                    className="min-w-0 px-2.5 text-right text-xs tabular-nums"
                  />
                  <InputGroupAddon align="inline-end" className="pr-2.5 pl-0.5">
                    <InputGroupText className="text-[11px] text-(--text-muted)">×</InputGroupText>
                  </InputGroupAddon>
                </InputGroup>
              </Field>

              <Field className="gap-1.5">
                <FieldLabel htmlFor="sim-bess-factor" className="text-xs font-medium text-(--text-soft)">
                  Battery factor
                </FieldLabel>
                <InputGroup>
                  <InputGroupInput
                    id="sim-bess-factor"
                    type="number"
                    min={0.1}
                    max={10}
                    step={0.1}
                    value={bessFactor}
                    onChange={(e) => setBessFactor(e.target.value)}
                    aria-label="Battery factor"
                    className="min-w-0 px-2.5 text-right text-xs tabular-nums"
                  />
                  <InputGroupAddon align="inline-end" className="pr-2.5 pl-0.5">
                    <InputGroupText className="text-[11px] text-(--text-muted)">×</InputGroupText>
                  </InputGroupAddon>
                </InputGroup>
              </Field>

              <Field className="gap-1.5">
                <FieldLabel htmlFor="sim-horizon" className="text-xs font-medium text-(--text-soft)">
                  Horizon
                </FieldLabel>
                <InputGroup>
                  <InputGroupInput
                    id="sim-horizon"
                    type="number"
                    min={1}
                    max={8760}
                    value={horizonHours}
                    onChange={(e) => setHorizonHours(e.target.value)}
                    aria-label="Horizon hours"
                    className="min-w-0 px-2.5 text-right text-xs tabular-nums"
                  />
                  <InputGroupAddon align="inline-end" className="pr-2.5 pl-0.5">
                    <InputGroupText className="text-[11px] text-(--text-muted)">h</InputGroupText>
                  </InputGroupAddon>
                </InputGroup>
              </Field>

              <Field className="gap-1.5">
                <FieldLabel htmlFor="sim-year" className="text-xs font-medium text-(--text-soft)">
                  Year (optional)
                </FieldLabel>
                <Input
                  id="sim-year"
                  inputSize="sm"
                  type="number"
                  min={2000}
                  max={2100}
                  placeholder="e.g. 2023"
                  value={simYear}
                  onChange={(e) => setSimYear(e.target.value)}
                  aria-label="Year"
                  className="tabular-nums"
                />
              </Field>
            </div>

            {error && (
              <Alert variant="danger" size="compact" role="alert">
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            )}
          </DialogBody>

          <DialogFooter>
            <Button
              type="button"
              onClick={onClose}
              variant="outline"
              size="sm"
              disabled={loading}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              loading={loading}
              variant="default"
              size="sm"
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
