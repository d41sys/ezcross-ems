'use client'

/**
 * What-If Panel — constraint-aware counterfactuals.
 * Adjust battery / PV / EV-shift sliders, generate a counterfactual and compare its KPIs
 * with the base scenario (DS Card, Slider, CardStat, Alert).
 */

import { useState } from 'react'
import { Lightbulb, Play, RotateCcw } from '@/components/ui/solar-icons'
import {
  Alert,
  AlertDescription,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardStat,
  CardTitle,
  Slider,
  Text,
  type CardStatTone,
} from '@/components/ui'

interface WhatIfPanelProps {
  simulationId: number
  baseScenario: {
    batteryCapacityKwh: number
    pvCapacityKwp: number
    totalCostEur: number
    gridImportKwh: number
    gridExportKwh: number
    selfSufficiencyPct: number
  }
  onGenerateCounterfactual: (parameters: {
    battery_capacity_kwh?: number
    pv_capacity_kwp?: number
    ev_charging_shift_hours?: number
  }) => Promise<CounterfactualResult>
  className?: string
}

interface CounterfactualResult {
  id: number
  simulation_id: number
  original_params: Record<string, number>
  counterfactual_params: Record<string, number>
  original_cost: number
  counterfactual_cost: number
  cost_delta: number
  cost_delta_pct: number
  kpi_deltas: {
    grid_import_kwh: number
    grid_export_kwh: number
    self_sufficiency_pct: number
  } | null
  created_at: string
}

interface ParameterSliderProps {
  id: string
  label: string
  value: number
  base: number
  min: number
  max: number
  step: number
  unit: string
  /** Formatted current value; defaults to `value unit`. */
  display?: string
  /** Tick labels under the track: [min, base, max]. */
  ticks: [string, string, string]
  disabled: boolean
  onChange: (value: number) => void
}

function ParameterSlider({ id, label, value, base, min, max, step, unit, display, ticks, disabled, onChange }: ParameterSliderProps) {
  const delta = value - base
  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-baseline justify-between gap-3">
        <Text size="sm" weight="medium" id={id} className="whitespace-nowrap">
          {label}
        </Text>
        <Text as="span" size="sm" mono className="whitespace-nowrap">
          {display ?? `${value.toFixed(1)} ${unit}`}
          {delta !== 0 && !display && (
            <Text as="span" tone="brand" className="ml-2">
              {delta > 0 ? '+' : ''}
              {delta.toFixed(1)} {unit}
            </Text>
          )}
        </Text>
      </div>
      <Slider min={min} max={max} step={step} value={value} onChange={onChange} disabled={disabled} aria-labelledby={id} />
      <div className="flex justify-between gap-2">
        {ticks.map((tick) => (
          <Text key={tick} as="span" variant="eyebrow" className="text-eyebrow-sm">
            {tick}
          </Text>
        ))}
      </div>
    </div>
  )
}

const signed = (value: number, digits: number, unit: string) => `${value > 0 ? '+' : ''}${value.toFixed(digits)}${unit}`

export function WhatIfPanel({
  simulationId: _simulationId,
  baseScenario,
  onGenerateCounterfactual,
  className,
}: WhatIfPanelProps) {
  const [batteryCapacity, setBatteryCapacity] = useState(baseScenario.batteryCapacityKwh)
  const [pvCapacity, setPvCapacity] = useState(baseScenario.pvCapacityKwp)
  const [evChargingShift, setEvChargingShift] = useState(0)

  const [isGenerating, setIsGenerating] = useState(false)
  const [counterfactual, setCounterfactual] = useState<CounterfactualResult | null>(null)
  const [error, setError] = useState<string | null>(null)

  const hasChanges =
    batteryCapacity !== baseScenario.batteryCapacityKwh ||
    pvCapacity !== baseScenario.pvCapacityKwp ||
    evChargingShift !== 0

  const handleGenerate = async () => {
    if (!hasChanges) return

    setIsGenerating(true)
    setError(null)

    try {
      const parameters: Record<string, number> = {}
      if (batteryCapacity !== baseScenario.batteryCapacityKwh) {
        parameters.battery_capacity_kwh = batteryCapacity
      }
      if (pvCapacity !== baseScenario.pvCapacityKwp) {
        parameters.pv_capacity_kwp = pvCapacity
      }
      if (evChargingShift !== 0) {
        parameters.ev_charging_shift_hours = evChargingShift
      }

      setCounterfactual(await onGenerateCounterfactual(parameters))
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to generate counterfactual')
      console.error('Counterfactual generation error:', err)
    } finally {
      setIsGenerating(false)
    }
  }

  const handleReset = () => {
    setBatteryCapacity(baseScenario.batteryCapacityKwh)
    setPvCapacity(baseScenario.pvCapacityKwp)
    setEvChargingShift(0)
    setCounterfactual(null)
    setError(null)
  }

  const kpi = counterfactual?.kpi_deltas
  const costTone: CardStatTone = !counterfactual || counterfactual.cost_delta === 0 ? 'default' : counterfactual.cost_delta < 0 ? 'success' : 'danger'

  return (
    <Card className={className}>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Lightbulb className="size-4 text-(--warning-solid)" aria-hidden="true" />
          What-if analysis
        </CardTitle>
        <CardDescription>Explore counterfactual scenarios by adjusting key parameters. Changes are constraint-aware.</CardDescription>
      </CardHeader>

      <CardContent className="flex flex-col gap-5">
        <div className="flex flex-col gap-4">
          <ParameterSlider
            id="battery-capacity-label"
            label="Battery capacity"
            value={batteryCapacity}
            base={baseScenario.batteryCapacityKwh}
            min={5}
            max={30}
            step={0.5}
            unit="kWh"
            ticks={['5 kWh', `Base ${baseScenario.batteryCapacityKwh.toFixed(1)} kWh`, '30 kWh']}
            disabled={isGenerating}
            onChange={setBatteryCapacity}
          />
          <ParameterSlider
            id="pv-capacity-label"
            label="PV capacity"
            value={pvCapacity}
            base={baseScenario.pvCapacityKwp}
            min={0}
            max={20}
            step={0.5}
            unit="kWp"
            ticks={['0 kWp', `Base ${baseScenario.pvCapacityKwp.toFixed(1)} kWp`, '20 kWp']}
            disabled={isGenerating}
            onChange={setPvCapacity}
          />
          <ParameterSlider
            id="ev-shift-label"
            label="EV charging time shift"
            value={evChargingShift}
            base={0}
            min={-6}
            max={6}
            step={1}
            unit="h"
            display={evChargingShift === 0 ? 'No shift' : `${evChargingShift > 0 ? '+' : ''}${evChargingShift} hours`}
            ticks={['−6 h earlier', 'Base', '+6 h later']}
            disabled={isGenerating}
            onChange={setEvChargingShift}
          />
        </div>

        <div className="flex gap-2">
          <Button onClick={handleGenerate} disabled={!hasChanges} loading={isGenerating} className="flex-1">
            {isGenerating ? (
              'Generating…'
            ) : (
              <>
                <Play data-icon="inline-start" aria-hidden="true" />
                Generate counterfactual
              </>
            )}
          </Button>
          <Button onClick={handleReset} variant="outline" disabled={!hasChanges || isGenerating}>
            <RotateCcw data-icon="inline-start" aria-hidden="true" />
            Reset
          </Button>
        </div>

        {error && (
          <Alert variant="danger" role="alert">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}

        {counterfactual && (
          <div role="region" aria-live="polite" aria-label="Counterfactual results" className="flex flex-col gap-4">
            <Text variant="eyebrow">Counterfactual results</Text>
            <div className="grid gap-5 rounded-lg border border-(--border-default) p-5 sm:grid-cols-2">
              <CardStat
                label="Total cost"
                value={`€${counterfactual.counterfactual_cost.toFixed(2)}`}
                delta={counterfactual.cost_delta === 0 ? undefined : signed(counterfactual.cost_delta, 2, ' €')}
                sublabel="vs baseline"
                tone={costTone}
              />
              {kpi && (
                <>
                  <CardStat
                    label="Self-sufficiency"
                    value={(baseScenario.selfSufficiencyPct + kpi.self_sufficiency_pct).toFixed(1)}
                    unit="%"
                    delta={kpi.self_sufficiency_pct === 0 ? undefined : signed(kpi.self_sufficiency_pct, 1, ' pp')}
                    sublabel="vs baseline"
                    tone={kpi.self_sufficiency_pct > 0 ? 'success' : 'default'}
                  />
                  <CardStat
                    label="Grid import"
                    value={(baseScenario.gridImportKwh + kpi.grid_import_kwh).toFixed(1)}
                    unit="kWh"
                    delta={kpi.grid_import_kwh === 0 ? undefined : signed(kpi.grid_import_kwh, 1, ' kWh')}
                    sublabel="vs baseline"
                    tone={kpi.grid_import_kwh < 0 ? 'success' : 'default'}
                  />
                  <CardStat
                    label="Grid export"
                    value={(baseScenario.gridExportKwh + kpi.grid_export_kwh).toFixed(1)}
                    unit="kWh"
                    delta={kpi.grid_export_kwh === 0 ? undefined : signed(kpi.grid_export_kwh, 1, ' kWh')}
                    sublabel="vs baseline"
                  />
                </>
              )}
            </div>

            <div className="flex flex-col gap-1.5">
              <Text variant="eyebrow">Changed parameters</Text>
              {Object.entries(counterfactual.counterfactual_params).map(([key, value]) => (
                <div key={key} className="flex items-baseline gap-1.5">
                  <Text as="span" size="sm" weight="medium" className="capitalize">
                    {key.replace(/_/g, ' ')}
                  </Text>
                  <Text as="span" size="sm" mono>
                    {value}
                  </Text>
                  {counterfactual.original_params[key] !== undefined && (
                    <Text as="span" size="sm" mono tone="muted">
                      (was {counterfactual.original_params[key]})
                    </Text>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        <Alert variant="neutral" icon={<Lightbulb aria-hidden="true" />}>
          <AlertDescription>
            Counterfactuals respect battery SoC limits, grid connection limits and physical asset constraints. Generation
            typically takes 5–10 seconds.
          </AlertDescription>
        </Alert>
      </CardContent>
    </Card>
  )
}
