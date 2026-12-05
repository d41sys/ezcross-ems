'use client'

import { useMemo, type ReactNode } from 'react'
import { Settings2 } from '@/components/ui/solar-icons'
import { Badge, Card, CardContent, CardHeader, CardTitle, Text } from '@/components/ui'
import type { Experiment, ExperimentResults } from '@/lib/api/experiments'
import { formatDateTime, formatDuration } from '@/lib/formatters'
import { ExecutionLog } from './execution-log'
import { evidenceText, formatMinutes, formatRawOutput, readForecastConfig } from './run-data'

/** Eyebrow label over a mono value, on a dashed baseline. */
export function DetailField({ label, value, size = 'sm' }: { label: string; value: string; size?: 'xs' | 'sm' }) {
  return (
    <div className="flex min-w-0 flex-col gap-1 border-b border-dashed border-(--border-subtle) pb-2">
      <Text variant="eyebrow" className="text-eyebrow-sm">{label}</Text>
      <Text variant="numeric" size={size} weight="semibold" tone="default" truncate title={value}>{value}</Text>
    </div>
  )
}

/** One titled group of `RunDetailsCard`: the title on the left, its fields flowing across the full width. */
export function DetailColumn({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section
      aria-label={title}
      className="grid min-w-0 grid-cols-1 gap-3 py-4 first:pt-0 last:pb-0 lg:grid-cols-[7rem_minmax(0,1fr)] lg:gap-6"
    >
      <Text as="h4" size="xs" weight="semibold" tone="soft" className="lg:pt-0.5">
        {title}
      </Text>
      <div className="grid grid-cols-2 gap-x-6 gap-y-3 md:grid-cols-3 xl:grid-cols-6">{children}</div>
    </section>
  )
}

/** "Run details" card: one `DetailColumn` row per group, hairlines between (forecast and optimisation results). */
export function RunDetailsCard({ children }: { children: ReactNode }) {
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="flex items-center gap-2">
          <Settings2 className="size-4 text-(--text-soft)" aria-hidden="true" />
          Run details
        </CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col divide-y divide-(--border-subtle)">{children}</CardContent>
    </Card>
  )
}

export interface RunDetailsProps {
  experiment: Experiment
  results: ExperimentResults | null
}

/** Run evidence: one card with run, data and model columns, then the execution log (with the raw output). */
export function RunDetails({ experiment, results }: RunDetailsProps) {
  const config = readForecastConfig(results)
  const rawOutput = useMemo(() => formatRawOutput(results?.rawOutput), [results?.rawOutput])
  const algorithms = experiment.algorithmIds.length > 0 ? experiment.algorithmIds.join(' → ') : 'Automatic selection'

  return (
    <div className="flex flex-col gap-6">
      <RunDetailsCard>
          <DetailColumn title="Run">
            <DetailField label="Service" value={experiment.service} />
            <DetailField label="Engine" value={experiment.engineName || experiment.engineId} />
            <DetailField label="Duration" value={formatDuration(experiment.durationSec)} />
            <DetailField label="Status" value={experiment.status} />
            <DetailField label="Created" value={formatDateTime(experiment.createdAt)} size="xs" />
            <DetailField
              label="Completed"
              value={experiment.completedAt ? formatDateTime(experiment.completedAt) : experiment.status === 'completed' ? '—' : 'Pending'}
              size="xs"
            />
          </DetailColumn>

          <DetailColumn title="Data">
            <DetailField label="Environment" value={experiment.environmentName || '—'} />
            <DetailField label="Dataset ID" value={experiment.datasetId?.toString() ?? '—'} />
            <DetailField label="Target" value={experiment.targetColumn ?? '—'} />
            <DetailField label="Weather" value={experiment.weatherSource ?? '—'} />
            <DetailField label="Horizon" value={`${experiment.forecastHorizonDays} day${experiment.forecastHorizonDays === 1 ? '' : 's'}`} />
            <DetailField
              label="Validation"
              value={experiment.validationWindowDays ? `${experiment.validationWindowDays} day${experiment.validationWindowDays === 1 ? '' : 's'}` : '—'}
            />
            <div className="col-span-2">
              <DetailField
                label={`Covariates (${experiment.covariateColumns.length})`}
                value={experiment.covariateColumns.length > 0 ? experiment.covariateColumns.join(', ') : 'None'}
                size="xs"
              />
            </div>
          </DetailColumn>

          <DetailColumn title="Model">
            <div className="col-span-2">
              <DetailField label="Algorithms" value={algorithms} />
            </div>
            {config ? (
              <>
                <DetailField label="Model" value={evidenceText(config.modelName)} />
                <DetailField label="Version" value={config.modelVersion != null ? `v${evidenceText(config.modelVersion)}` : '—'} />
                <DetailField label="Resolution" value={formatMinutes(Number(config.resolutionMinutes))} />
                <DetailField label="Horizon" value={config.forecastHorizonSteps != null ? `${evidenceText(config.forecastHorizonSteps)} steps` : '—'} />
                <DetailField label="Artifact" value={typeof config.artifactSha256 === 'string' ? config.artifactSha256.slice(0, 12) : '—'} />
                <DetailField label="Updated" value={evidenceText(config.updateTime)} size="xs" />
                <DetailField label="Target role" value={evidenceText(config.targetRole)} />
                <DetailField label="Input roles" value={evidenceText(config.seriesRoles)} />
              </>
            ) : null}
            {experiment.kpiIds.length > 0 && (
              <div className="col-span-2 flex flex-col gap-1.5">
                <Text variant="eyebrow" className="text-eyebrow-sm">KPIs computed</Text>
                <div className="flex flex-wrap gap-1.5">
                  {experiment.kpiIds.map((kpi) => (
                    <Badge key={kpi} variant="outline" size="sm">{kpi}</Badge>
                  ))}
                </div>
              </div>
            )}
          </DetailColumn>
      </RunDetailsCard>

      <ExecutionLog
        logs={experiment.logs}
        rawOutput={rawOutput}
        bodyClassName="max-h-80"
      />
    </div>
  )
}
