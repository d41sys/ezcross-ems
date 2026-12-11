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
      <DialogContent
        size="lg"
        showCloseButton={!isRunning}
        className="gap-0 overflow-hidden rounded-xl border-(--border-default) p-0 shadow-none"
      >
        <div className="flex shrink-0 items-start gap-3 border-b border-(--border-subtle) px-5 py-4 pr-12">
          <span
            aria-hidden="true"
            className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-[8px] border border-(--border-subtle) bg-(--surface-subtle) text-(--accent-text)"
          >
            <Play className="size-4" />
          </span>
          <DialogHeader className="gap-1 pr-0">
            <div className="flex flex-wrap items-center gap-2">
              <DialogTitle className="text-base leading-tight">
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
            <DialogDescription className="text-xs leading-normal text-(--text-muted) text-pretty">
              {scope ? `Target: ${scope.kind === 'community' ? 'community' : 'building'} ${scope.name}. ` : ''}
              Choose the execution method and which TROEF KPIs appear in the results.
            </DialogDescription>
          </DialogHeader>
        </div>

        <DialogBody className="m-0 flex flex-col gap-3.5 px-5 py-4">
          {isRunning ? (
            <Alert
              variant="success"
              title="AI runner is processing your experiments"
              description="Preparing optimisation inputs and dispatching the selected experiments. Visualization opens when results are ready."
            >
              <Progress value={Math.round(progress)} variant="success" size="md" label="Progress" showValue className="mt-3" />
            </Alert>
          ) : null}

          <section className="flex flex-col gap-2.5 rounded-[10px] border border-(--border-subtle) bg-(--surface-bg) p-3.5">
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
                <SelectTrigger id="run-experiment-algorithm" aria-label="Algorithm method" className="h-8 rounded-[7px] text-xs">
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

          <section className="flex flex-col gap-2.5 rounded-[10px] border border-(--border-subtle) bg-(--surface-bg) p-3.5">
            <div className="flex items-center justify-between gap-2">
              <Text as="h3" variant="eyebrow" className="text-[11px] text-(--text-soft)">
                KPIs
              </Text>
              <span className="rounded-[5px] bg-(--surface-subtle) px-2 py-0.5 font-mono text-[11px] tabular-nums text-(--text-muted)">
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
                      'rounded-[8px] border px-3 py-2 transition-[background-color,border-color] duration-150',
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

        <DialogFooter className="flex-row items-center justify-end gap-2 border-t border-(--border-subtle) bg-(--surface-subtle)/40 px-5 py-3">
          {isRunning ? (
            <Button type="button" variant="destructive" size="sm" onClick={onStop} className="h-8 gap-1.5 rounded-[7px] px-3 text-xs [&_svg]:size-3.5">
              <Square fill="currentColor" aria-hidden="true" />
              Stop
            </Button>
          ) : (
            <Button type="button" variant="outline" size="sm" onClick={onClose} className="h-8 rounded-[7px] px-3 text-xs">
              Cancel
            </Button>
          )}
          <Button
            type="button"
            size="sm"
            onClick={onRun}
            loading={isRunning}
            disabled={selectedCount === 0 || noKpis}
            className="h-8 gap-1.5 rounded-[7px] px-3.5 text-xs [&_svg]:size-3.5"
          >
            {isRunning ? null : <Play aria-hidden="true" />}
            {isRunning ? 'Running…' : 'Run'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
