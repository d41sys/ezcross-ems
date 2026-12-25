'use client'

import { useState } from 'react'
import { Plus, Building2, Users, Cpu } from '@/components/ui/solar-icons'
import {
  Button,
  Card,
  Checkbox,
  Collapse,
  CardContent,
  CardHeader,
  CardTitle,
  Alert,
  Form,
  FormControl,
  FormItem,
  FormLabel,
  Input,
  FieldLabel,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Text,
} from '@/components/ui'
import { apiFetch } from '@/lib/api'
import type { Strategy, SimulationScope, AlgorithmType } from '@/types/simulation'
import type { Building } from '@/lib/api/environments'

// ─── Local LEC type ───────────────────────────────────────────────────────────

interface LECItem {
  id: number
  name: string
}

// ─── Props ────────────────────────────────────────────────────────────────────

export interface StrategyPanelProps {
  scenarioId: number
  token: string
  buildings: Building[]
  lecs: LECItem[]
  onSuccess: (strategy: Strategy) => void
}

// ─── Form state ───────────────────────────────────────────────────────────────

interface StrategyFormData {
  name: string
  scope: SimulationScope
  building_id: string
  lec_id: string
  lec_ids: string[]
  algorithm: AlgorithmType
  soc_min: string
  soc_max: string
  initial_soc: string
  ramp_rate_kw: string
  cycle_limit: string
}

const DEFAULT_FORM: StrategyFormData = {
  name: '',
  scope: 'BUILDING',
  building_id: '',
  lec_id: '',
  lec_ids: [],
  algorithm: 'MILP',
  soc_min: '20',
  soc_max: '90',
  initial_soc: '50',
  ramp_rate_kw: '',
  cycle_limit: '',
}

const ALGORITHMS: {
  value: AlgorithmType
  label: string
  description: string
  lecOnly?: boolean
}[] = [
  { value: 'MILP', label: 'MILP', description: 'Mixed-integer linear programming (recommended)' },
  { value: 'MPC', label: 'MPC', description: 'Model predictive control' },
  { value: 'RULE_BASED', label: 'Rule-based', description: 'Heuristic rule-based dispatch' },
  {
    value: 'DISTRICT_MILP',
    label: 'District MILP',
    description: 'Multi-building LEC coordination with shared transformer',
    lecOnly: true,
  },
  {
    value: 'QMIX',
    label: 'QMIX (multi-agent RL)',
    description: 'Multi-agent RL battery coordination across the community',
    lecOnly: true,
  },
  { value: 'AUTO', label: 'Auto', description: 'Let the system choose' },
]

// Algorithms that only make sense at LEC scope (derived from ALGORITHMS).
const LEC_ONLY_ALGORITHMS: ReadonlySet<AlgorithmType> = new Set(
  ALGORITHMS.filter(a => a.lecOnly).map(a => a.value)
)

// ─── Component ────────────────────────────────────────────────────────────────

export function StrategyPanel({
  scenarioId,
  token,
  buildings,
  lecs,
  onSuccess,
}: StrategyPanelProps) {
  const [form, setForm] = useState<StrategyFormData>(DEFAULT_FORM)
  const [isPending, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const update = (partial: Partial<StrategyFormData>) =>
    setForm(prev => ({ ...prev, ...partial }))

  const handleScopeChange = (scope: SimulationScope) =>
    update({
      scope,
      building_id: '',
      lec_id: '',
      lec_ids: [],
      // LEC-only algorithms (DISTRICT_MILP, QMIX) fall back to MILP off-LEC.
      algorithm:
        scope !== 'LEC' && LEC_ONLY_ALGORITHMS.has(form.algorithm)
          ? 'MILP'
          : form.algorithm,
    })

  function validate(): string | null {
    if (!form.name.trim()) return 'Strategy name is required.'
    if (form.scope === 'BUILDING' && !form.building_id)
      return 'Please select a building for BUILDING scope.'
    if (form.scope === 'LEC' && !form.lec_id)
      return 'Please select an energy community for LEC scope.'
    if (form.scope === 'NETWORK' && form.lec_ids.length < 2)
      return 'Please select at least two energy communities for NETWORK scope.'
    const min = parseFloat(form.soc_min)
    const max = parseFloat(form.soc_max)
    const init = parseFloat(form.initial_soc)
    if (isNaN(min) || min < 0 || min > 100) return 'SoC min must be between 0 and 100.'
    if (isNaN(max) || max < 0 || max > 100) return 'SoC max must be between 0 and 100.'
    if (isNaN(init) || init < 0 || init > 100) return 'Initial SoC must be between 0 and 100.'
    if (min >= max) return 'SoC min must be less than SoC max.'
    return null
  }

  async function handleSubmit() {
    const validationError = validate()
    if (validationError) {
      setError(validationError)
      return
    }
    setSubmitting(true)
    setError(null)
    try {
      const parameters: Record<string, unknown> = {
        soc_min: parseFloat(form.soc_min) / 100,
        soc_max: parseFloat(form.soc_max) / 100,
        initial_soc: parseFloat(form.initial_soc) / 100,
      }
      if (form.ramp_rate_kw) parameters.ramp_rate_kw = parseFloat(form.ramp_rate_kw)
      if (form.cycle_limit) parameters.cycle_limit_per_day = parseFloat(form.cycle_limit)
      // NETWORK scope: member LECs live in parameters.lec_ids (no FK column).
      if (form.scope === 'NETWORK') {
        parameters.lec_ids = form.lec_ids.map(id => parseInt(id))
      }

      const strategy = await apiFetch<Strategy>(`/scenarios/${scenarioId}/strategies`, {
        method: 'POST',
        body: JSON.stringify({
          name: form.name.trim(),
          scope: form.scope,
          building_id: form.scope === 'BUILDING' ? parseInt(form.building_id) : null,
          lec_id: form.scope === 'LEC' ? parseInt(form.lec_id) : null,
          algorithm: form.algorithm,
          parameters,
        }),
        token,
      })

      setForm(DEFAULT_FORM)
      onSuccess(strategy)
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to create strategy'
      setError(msg)
    } finally {
      setSubmitting(false)
    }
  }

  const isBuilding = form.scope === 'BUILDING'
  const isNetwork = form.scope === 'NETWORK'

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm flex items-center gap-2">
          <Plus className="h-4 w-4 text-(--accent-text)" aria-hidden="true" />
          Add new strategy
        </CardTitle>
      </CardHeader>
      <CardContent>
        <Form
          onSubmit={handleSubmit}
          className="space-y-4"
          aria-label="Add strategy form"
        >
          {error && <Alert variant="danger" description={error} />}

          {/* Name */}
          <FormItem>
            <FormLabel htmlFor="strategy-name">Strategy name</FormLabel>
            <FormControl>
              <Input
                id="strategy-name"
                value={form.name}
                onChange={e => update({ name: e.target.value })}
                placeholder="e.g. Building MILP optimisation"
                required
                aria-required="true"
              />
            </FormControl>
          </FormItem>

          {/* Scope + Target */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div className="flex flex-col gap-1.5">
              <FieldLabel
                className="text-base font-medium text-(--text-soft)"
                id="scope-label"
              >
                Scope
              </FieldLabel>
              <Select
                value={form.scope}
                onValueChange={v => handleScopeChange(v as SimulationScope)}
              >
                <SelectTrigger aria-labelledby="scope-label">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="BUILDING">
                    <Text as="span" className="flex items-center gap-1.5">
                      <Building2 className="h-3.5 w-3.5" aria-hidden="true" />
                      Building
                    </Text>
                  </SelectItem>
                  <SelectItem value="LEC">
                    <Text as="span" className="flex items-center gap-1.5">
                      <Users className="h-3.5 w-3.5" aria-hidden="true" />
                      Energy community
                    </Text>
                  </SelectItem>
                  <SelectItem value="NETWORK">
                    <Text as="span" className="flex items-center gap-1.5">
                      <Users className="h-3.5 w-3.5" aria-hidden="true" />
                      Network (Multi-LEC)
                    </Text>
                  </SelectItem>
                </SelectContent>
              </Select>
            </div>

            <div className="flex flex-col gap-1.5">
              <FieldLabel
                className="text-base font-medium text-(--text-soft)"
                id="target-label"
              >
                {isBuilding ? 'Building' : isNetwork ? 'Energy communities' : 'Energy community'}
              </FieldLabel>
              <div>
              <Collapse open={isBuilding} innerClassName="-m-1 p-1">
                <Select
                  value={form.building_id}
                  onValueChange={v => update({ building_id: v })}
                  disabled={buildings.length === 0}
                >
                  <SelectTrigger aria-labelledby="target-label">
                    <SelectValue
                      placeholder={buildings.length === 0 ? 'No buildings found' : 'Select building'}
                    />
                  </SelectTrigger>
                  <SelectContent>
                    {buildings.map(b => (
                      <SelectItem key={b.id} value={String(b.id)}>
                        {b.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Collapse>
              <Collapse open={isNetwork} innerClassName="-m-1 p-1">
                <div
                  className="flex flex-col gap-1.5 rounded-md border border-(--border-default) p-2 max-h-40 overflow-y-auto"
                  role="group"
                  aria-labelledby="target-label"
                >
                  {lecs.length === 0 ? (
                    <Text size="sm" tone="soft">
                      No communities configured
                    </Text>
                  ) : (
                    lecs.map(l => {
                      const idStr = String(l.id)
                      const checked = form.lec_ids.includes(idStr)
                      return (
                        <FieldLabel
                          key={l.id}
                          htmlFor={`strategy-lec-${idStr}`}
                          className="flex items-center gap-2 text-sm text-(--text-soft)"
                        >
                          <Checkbox
                            id={`strategy-lec-${idStr}`}
                            checked={checked}
                            onCheckedChange={(checked) =>
                              update({
                                lec_ids: checked
                                  ? [...form.lec_ids, idStr]
                                  : form.lec_ids.filter(x => x !== idStr),
                              })
                            }
                            aria-label={l.name}
                          />
                          {l.name}
                        </FieldLabel>
                      )
                    })
                  )}
                </div>
              </Collapse>
              <Collapse open={!isBuilding && !isNetwork} innerClassName="-m-1 p-1">
                <Select
                  value={form.lec_id}
                  onValueChange={v => update({ lec_id: v })}
                  disabled={lecs.length === 0}
                >
                  <SelectTrigger aria-labelledby="target-label">
                    <SelectValue
                      placeholder={lecs.length === 0 ? 'No communities configured' : 'Select community'}
                    />
                  </SelectTrigger>
                  <SelectContent>
                    {lecs.map(l => (
                      <SelectItem key={l.id} value={String(l.id)}>
                        {l.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Collapse>
              </div>
            </div>
          </div>

          {/* Algorithm */}
          <div className="flex flex-col gap-1.5">
              <FieldLabel
                className="flex items-center gap-1.5 text-base font-medium text-(--text-soft)"
                id="algo-label"
              >
              <Cpu className="h-3.5 w-3.5" aria-hidden="true" />
              Algorithm
            </FieldLabel>
            <Select
              value={form.algorithm}
              onValueChange={v => update({ algorithm: v as AlgorithmType })}
            >
              <SelectTrigger aria-labelledby="algo-label">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {ALGORITHMS.filter(a => !a.lecOnly || form.scope === 'LEC').map(a => (
                  <SelectItem key={a.value} value={a.value}>
                    <div className="flex flex-col">
                      <Text as="span" weight="medium">{a.label}</Text>
                      <Text as="span" size="sm" tone="soft">{a.description}</Text>
                    </div>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          {/* BESS Constraints */}
          <fieldset className="space-y-3 rounded-lg border border-(--border-default) p-4">
            <Text as="legend" variant="eyebrow" className="px-1">
              BESS constraints
            </Text>
            <div className="grid grid-cols-3 gap-3">
              <FormItem>
                <FormLabel htmlFor="soc-min">SoC min (%)</FormLabel>
                <FormControl>
                  <Input
                    id="soc-min"
                    type="number"
                    min="0"
                    max="99"
                    step="1"
                    value={form.soc_min}
                    onChange={e => update({ soc_min: e.target.value })}
                  />
                </FormControl>
              </FormItem>
              <FormItem>
                <FormLabel htmlFor="soc-max">SoC max (%)</FormLabel>
                <FormControl>
                  <Input
                    id="soc-max"
                    type="number"
                    min="1"
                    max="100"
                    step="1"
                    value={form.soc_max}
                    onChange={e => update({ soc_max: e.target.value })}
                  />
                </FormControl>
              </FormItem>
              <FormItem>
                <FormLabel htmlFor="initial-soc">Initial SoC (%)</FormLabel>
                <FormControl>
                  <Input
                    id="initial-soc"
                    type="number"
                    min="0"
                    max="100"
                    step="1"
                    value={form.initial_soc}
                    onChange={e => update({ initial_soc: e.target.value })}
                  />
                </FormControl>
              </FormItem>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <FormItem>
                <FormLabel htmlFor="ramp-rate">Ramp rate (kW)</FormLabel>
                <FormControl>
                  <Input
                    id="ramp-rate"
                    type="number"
                    min="0"
                    step="0.1"
                    placeholder="Unlimited"
                    value={form.ramp_rate_kw}
                    onChange={e => update({ ramp_rate_kw: e.target.value })}
                  />
                </FormControl>
                <Text size="xs" tone="soft" className="mt-1">Maximum charge/discharge ramp per hour</Text>
              </FormItem>
              <FormItem>
                <FormLabel htmlFor="cycle-limit">Cycle limit (per day)</FormLabel>
                <FormControl>
                  <Input
                    id="cycle-limit"
                    type="number"
                    min="0"
                    step="0.5"
                    placeholder="Unlimited"
                    value={form.cycle_limit}
                    onChange={e => update({ cycle_limit: e.target.value })}
                  />
                </FormControl>
                <Text size="xs" tone="soft" className="mt-1">Max full charge/discharge cycles per day</Text>
              </FormItem>
            </div>
          </fieldset>

          <div className="flex justify-end">
            <Button type="submit" loading={isPending} aria-live="polite">
              {isPending ? 'Adding…' : <><Plus className="h-4 w-4" data-icon="inline-start" aria-hidden="true" /> Add strategy</>}
            </Button>
          </div>
        </Form>
      </CardContent>
    </Card>
  );
}
