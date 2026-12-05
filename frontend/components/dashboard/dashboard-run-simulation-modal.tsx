'use client'

import { Play, Square } from '@/components/ui/solar-icons'
import {
  Alert,
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
  FieldLegend,
  FieldSet,
  Progress,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Switch,
  Text,
} from '@/components/ui'
import type { RunSimulationConfig } from '@/types/environment-metadata'

export type { RunSimulationConfig }

/** Backend algorithm that dispatches a whole community (LEC); every other algorithm solves one building. */
export const COMMUNITY_ALGORITHM = 'TROEF LEC Model'
export const DEFAULT_BUILDING_ALGORITHM = 'TROEF Building Model'

interface DashboardRunSimulationModalProps {
  open: boolean
  selectedCount: number
  config: RunSimulationConfig
  /** Target of the run; a community run offers only the community algorithm. */
  scope?: { kind: 'building' | 'community'; name: string }
  progress?: number
  onChange: (config: RunSimulationConfig) => void
  onClose: () => void
  onRun: () => void
  onStop?: () => void
  isRunning?: boolean
}

const KPI_OPTIONS = [
  { id: 'SC', label: 'Self-consumption (SC)' },
  { id: 'SS', label: 'Self-sufficiency (SS)' },
  { id: 'BESS', label: 'Battery use' },
  { id: 'FP', label: 'Battery flex' },
  { id: 'Cap', label: 'Battery capacity' },
  { id: 'Cost', label: 'Cost' },
] as const

const ALGORITHM_OPTIONS = [
  DEFAULT_BUILDING_ALGORITHM,
  'Cost Priority',
  'Self-Consumption Priority',
  'Rule-Based',
  'Yearly MILP',
  'Rolling MPC (24h / 4h step)',
] as const

export function DashboardRunSimulationModal({
  open,
  selectedCount,
  config,
  scope,
  progress = 0,
  onChange,
  onClose,
  onRun,
  onStop,
  isRunning = false,
}: DashboardRunSimulationModalProps) {
  const noKpis = config.selectedKpis.length === 0

  return (
    <Dialog open={open} onOpenChange={(next) => { if (!next && !isRunning) onClose() }}>
      <DialogContent size="lg" showCloseButton={!isRunning}>
        <DialogHeader>
          <Text variant="eyebrow">Run experiment</Text>
          <DialogTitle>
            Run{' '}
            <Text as="span" variant="inherit" mono>
              {selectedCount}
            </Text>{' '}
            {selectedCount === 1 ? 'Experiment' : 'Experiments'}
          </DialogTitle>
          <DialogDescription className="text-pretty">
            {scope ? `Target: ${scope.kind === 'community' ? 'community' : 'building'} ${scope.name}. ` : ''}
            Choose the execution method and which TROEF KPIs appear in the results.
          </DialogDescription>
        </DialogHeader>

        <div className="flex flex-col gap-4">
          {isRunning ? (
            <Alert
              variant="success"
              title="AI runner is processing your experiments"
              description="Preparing optimisation inputs and dispatching the selected experiments. Visualization opens when results are ready."
            >
              <Progress value={Math.round(progress)} variant="success" size="md" label="Progress" showValue className="mt-3" />
            </Alert>
          ) : null}

          <Field>
            <FieldLabel htmlFor="run-experiment-algorithm">Method</FieldLabel>
            <Select
              value={config.algorithm}
              onValueChange={(algorithm) => onChange({ ...config, algorithm })}
              disabled={isRunning || scope?.kind === 'community'}
            >
              <SelectTrigger id="run-experiment-algorithm" aria-label="Algorithm method">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {(scope?.kind === 'community' ? [COMMUNITY_ALGORITHM] : ALGORITHM_OPTIONS).map((option) => (
                  <SelectItem key={option} value={option}>
                    {option}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <FieldDescription>Dispatch strategy used for every selected experiment.</FieldDescription>
          </Field>

          <FieldSet>
            <FieldLegend>KPIs</FieldLegend>
            <div className="grid gap-x-6 gap-y-3 rounded-lg border border-(--border-default) p-4 sm:grid-cols-2">
              {KPI_OPTIONS.map((option) => {
                const active = config.selectedKpis.includes(option.id)
                return (
                  <Switch
                    key={option.id}
                    reverse
                    label={option.label}
                    checked={active}
                    disabled={isRunning}
                    onCheckedChange={() =>
                      onChange({
                        ...config,
                        selectedKpis: active
                          ? config.selectedKpis.filter((item) => item !== option.id)
                          : [...config.selectedKpis, option.id],
                      })
                    }
                  />
                )
              })}
            </div>
            {noKpis ? <FieldError>Select at least one KPI to run.</FieldError> : null}
          </FieldSet>
        </div>

        <DialogFooter>
          {isRunning ? (
            <Button type="button" variant="destructive" onClick={onStop}>
              <Square fill="currentColor" aria-hidden="true" />
              Stop
            </Button>
          ) : (
            <Button type="button" variant="secondary" onClick={onClose}>
              Cancel
            </Button>
          )}
          <Button type="button" onClick={onRun} loading={isRunning} disabled={selectedCount === 0 || noKpis}>
            {isRunning ? null : <Play aria-hidden="true" />}
            {isRunning ? 'Running…' : 'Run'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
