'use client'

import { useEffect, useState } from 'react'
import { FlaskConical, PlayCircle } from '@/components/ui/solar-icons'
import {
  Alert,
  Button,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  EmptyState,
  Field,
  FieldLabel,
  Input,
  InputGroup,
  InputGroupAddon,
  InputGroupInput,
  InputGroupText,
  Link,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui'
import { createEnvironmentSimulation, getBuildings, type Building } from '@/lib/api'
import { useFocusTrap } from '@/hooks/use-focus-trap'

export interface SimulationsFormDialogProps {
  envId: number
  token: string
  onClose: () => void
  onCreated: () => void
}

interface NumberFieldProps {
  id: string
  label: string
  unit: string
  min: number
  max?: number
  step?: 'any'
  value: string
  onChange: (value: string) => void
}

function NumberField({ id, label, unit, onChange, ...input }: NumberFieldProps) {
  return (
    <Field className="gap-1.5">
      <FieldLabel htmlFor={id} className="text-xs font-medium text-(--text-soft)">
        {label}
      </FieldLabel>
      <InputGroup>
        <InputGroupInput
          {...input}
          id={id}
          type="number"
          required
          onChange={(e) => onChange(e.target.value)}
          className="min-w-0 px-2.5 text-right text-xs tabular-nums"
        />
        <InputGroupAddon align="inline-end" className="pr-2.5 pl-0.5">
          <InputGroupText className="text-[11px] text-(--text-muted)">{unit}</InputGroupText>
        </InputGroupAddon>
      </InputGroup>
    </Field>
  )
}

export function SimulationsFormDialog({ envId, token, onClose, onCreated }: SimulationsFormDialogProps) {
  const [buildings, setBuildings] = useState<Building[] | null>(null)
  const [buildingsError, setBuildingsError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [name, setName] = useState('')
  const [buildingId, setBuildingId] = useState('')
  const [pvFactor, setPvFactor] = useState('1.0')
  const [bessFactor, setBessFactor] = useState('1.0')
  const [horizonHours, setHorizonHours] = useState('24')
  const [gridLimit, setGridLimit] = useState('100')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const focusTrapRef = useFocusTrap(true)

  useEffect(() => {
    let cancelled = false
    getBuildings(token, envId)
      .then((list) => {
        if (cancelled) return
        setBuildings(list)
        setBuildingsError('')
        if (list.length === 1) setBuildingId(String(list[0].id))
      })
      .catch((err) => {
        if (!cancelled) setBuildingsError(err instanceof Error ? err.message : 'Please try again.')
      })
    return () => {
      cancelled = true
    }
  }, [envId, token, attempt])

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      await createEnvironmentSimulation(token, envId, {
        name: name.trim(),
        building_id: Number(buildingId),
        pv_factor: Number(pvFactor),
        bess_factor: Number(bessFactor),
        horizon_hours: Number(horizonHours),
        power_contract_kw: Number(gridLimit),
      })
      onCreated()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create experiment.')
      setLoading(false)
    }
  }

  const noBuildings = buildings?.length === 0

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
            Rule-based dispatch of one building. Demand and solar are estimated from its type, floor area and panels;
            uploaded profiles are not used. Demand above the grid limit is not supplied.
          </DialogDescription>
        </DialogHeader>

        <form id="simulation-form" onSubmit={handleSubmit} className="flex min-h-0 flex-1 flex-col">
          <DialogBody className="flex flex-col gap-3.5">
            {noBuildings ? (
              <EmptyState
                size="compact"
                icon={<FlaskConical />}
                title="No buildings yet"
                description="An experiment needs a building. Add one to this environment first."
                action={
                  <Button asChild size="sm">
                    <Link href={`/environments/${envId}`} animation="none">Open environment</Link>
                  </Button>
                }
              />
            ) : (
              <>
                {buildingsError && (
                  <Alert
                    variant="danger"
                    size="compact"
                    title="Buildings could not be loaded"
                    description={buildingsError}
                    action={
                      <Button type="button" size="sm" variant="outline" onClick={() => setAttempt((n) => n + 1)}>
                        Try again
                      </Button>
                    }
                  />
                )}

                <Field className="gap-1.5">
                  <FieldLabel htmlFor="simulation-name" className="text-xs font-medium text-(--text-soft)">
                    Name
                  </FieldLabel>
                  <Input
                    id="simulation-name"
                    inputSize="sm"
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="Office with double PV"
                    maxLength={200}
                    required
                    autoFocus
                  />
                </Field>

                <Field className="gap-1.5">
                  <FieldLabel htmlFor="simulation-building" className="text-xs font-medium text-(--text-soft)">
                    Building
                  </FieldLabel>
                  <Select value={buildingId} onValueChange={setBuildingId} disabled={!buildings}>
                    <SelectTrigger id="simulation-building" className="text-xs">
                      <SelectValue placeholder={buildings || buildingsError ? 'Choose a building' : 'Loading buildings…'} />
                    </SelectTrigger>
                    <SelectContent>
                      {buildings?.map((building) => (
                        <SelectItem key={building.id} value={String(building.id)} className="text-xs">
                          {building.name}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Field>

                <div className="grid grid-cols-2 gap-3 rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-3.5">
                  <NumberField id="sim-pv-factor" label="PV factor" unit="×" min={0.1} max={10} step="any" value={pvFactor} onChange={setPvFactor} />
                  <NumberField id="sim-bess-factor" label="Battery factor" unit="×" min={0.1} max={10} step="any" value={bessFactor} onChange={setBessFactor} />
                  <NumberField id="sim-horizon" label="Horizon" unit="h" min={1} max={8760} value={horizonHours} onChange={setHorizonHours} />
                  <NumberField id="sim-grid-limit" label="Grid limit" unit="kW" min={0.1} step="any" value={gridLimit} onChange={setGridLimit} />
                </div>

                {error && <Alert variant="danger" size="compact" description={error} />}
              </>
            )}
          </DialogBody>

          <DialogFooter>
            <Button type="button" onClick={onClose} variant="outline" size="sm" disabled={loading}>
              Cancel
            </Button>
            {!noBuildings && (
              <Button
                type="submit"
                loading={loading}
                size="sm"
                disabled={!name.trim() || !buildingId}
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
            )}
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
