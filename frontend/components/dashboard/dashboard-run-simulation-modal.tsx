'use client'

import { Building2, Network, Play, SlidersHorizontal, Square } from '@/components/ui/solar-icons'
import {
  Alert,
  Badge,
  Button,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
  Progress,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Switch,
  Text,
} from '@/components/ui'
import { cn } from '@/lib/utils'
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
        <DialogHeader icon={<Play />}>
          <div className="flex flex-wrap items-center gap-2">
            <DialogTitle>
              Run{' '}
              <Text as="span" variant="inherit" mono>
                {selectedCount}
              </Text>{' '}
              {selectedCount === 1 ? 'Experiment' : 'Experiments'}
            </DialogTitle>
            {scope ? (
              <Badge variant="neutral" size="xs" className="gap-1">
                {scope.kind === 'community' ? (
                  <Network className="size-3" aria-hidden="true" />
                ) : (
                  <Building2 className="size-3" aria-hidden="true" />
                )}
                {scope.name}
              </Badge>
            ) : null}
          </div>
          <DialogDescription className="text-pretty">
            {scope ? `Target: ${scope.kind === 'community' ? 'community' : 'building'} ${scope.name}. ` : ''}
            Choose the execution method and which TROEF KPIs appear in the results.
          </DialogDescription>
        </DialogHeader>

        <DialogBody className="flex flex-col gap-3.5">
          {isRunning ? (
            <Alert
              variant="success"
              title="AI runner is processing your experiments"
              description="Preparing optimisation inputs and dispatching the selected experiments. Visualization opens when results are ready."
            >
              <Progress value={Math.round(progress)} variant="success" size="md" label="Progress" showValue className="mt-3" />
            </Alert>
          ) : null}

          <section className="flex flex-col gap-2.5 rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-3.5">
            <div className="flex items-center gap-1.5">
              <SlidersHorizontal className="size-3.5 text-(--accent-text)" aria-hidden="true" />
              <Text as="h3" variant="eyebrow" className="text-[11px] text-(--text-soft)">
                Dispatch strategy
              </Text>
            </div>
            <Field className="gap-1.5">
              <FieldLabel htmlFor="run-experiment-algorithm" className="text-xs font-medium text-(--text-soft)">
                Method
              </FieldLabel>
              <Select
                value={config.algorithm}
                onValueChange={(algorithm) => onChange({ ...config, algorithm })}
                disabled={isRunning || scope?.kind === 'community'}
              >
                <SelectTrigger id="run-experiment-algorithm" aria-label="Algorithm method" className="text-xs">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {(scope?.kind === 'community' ? [COMMUNITY_ALGORITHM] : ALGORITHM_OPTIONS).map((option) => (
                    <SelectItem key={option} value={option} className="text-xs">
                      {option}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <FieldDescription className="text-[11px]">
                Dispatch strategy used for every selected experiment.
              </FieldDescription>
            </Field>
          </section>

          <section className="flex flex-col gap-2.5 rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-3.5">
            <div className="flex items-center justify-between gap-2">
              <Text as="h3" variant="eyebrow" className="text-[11px] text-(--text-soft)">
                KPIs
              </Text>
              <span className="rounded-[6px] bg-(--surface-subtle) px-2 py-0.5 text-[11px] tabular-nums text-(--text-muted)">
                {config.selectedKpis.length} / {KPI_OPTIONS.length} active
              </span>
            </div>
            <div className="grid gap-2 sm:grid-cols-2">
              {KPI_OPTIONS.map((option) => {
                const active = config.selectedKpis.includes(option.id)
                return (
                  <div
                    key={option.id}
                    className={cn(
                      'rounded-md border px-3 py-2 transition-[background-color,border-color] duration-150',
                      active
                        ? 'border-(--interactive-selected-border) bg-(--interactive-selected-bg)/60'
                        : 'border-(--border-subtle) bg-(--surface-subtle)/35',
                    )}
                  >
                    <Switch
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
                  </div>
                )
              })}
            </div>
            {noKpis ? <FieldError>Select at least one KPI to run.</FieldError> : null}
          </section>
        </DialogBody>

        <DialogFooter>
          {isRunning ? (
            <Button type="button" variant="destructive" size="sm" onClick={onStop}>
              <Square fill="currentColor" aria-hidden="true" />
              Stop
            </Button>
          ) : (
            <Button type="button" variant="outline" size="sm" onClick={onClose}>
              Cancel
            </Button>
          )}
          <Button
            type="button"
            size="sm"
            onClick={onRun}
            loading={isRunning}
            disabled={selectedCount === 0 || noKpis}
          >
            {isRunning ? null : <Play aria-hidden="true" />}
            {isRunning ? 'Running…' : 'Run'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
