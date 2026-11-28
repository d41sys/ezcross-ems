'use client'

import type { ExplanationArtifact, ExplanationBlock } from '@/types/explanation-artifact'
import { Card, EmptyState, Progress, Text } from '@/components/ui'
import { cn } from '@/lib/utils'
import { formatQuantity, humanize, payloadOf, type ResidualsPayload, type UncertaintyPayload } from './evidence'

interface QualityPanelProps {
  artifact: ExplanationArtifact
  /** Unit of the forecast target (from the residuals block); error metrics are shown in it. */
  units?: string
  /** Adds bias, largest miss and validation size from the residuals block. */
  residuals?: ExplanationBlock | null
  /** Adds the mean band width from the uncertainty block. */
  uncertainty?: ExplanationBlock | null
  className?: string
}

/** P10–P90 is an 80% interval: coverage within ±5 pp of that is calibrated. */
const NOMINAL_COVERAGE = 0.8

const LABELS: Record<string, string> = {
  mae: 'MAE',
  rmse: 'RMSE',
  coverage_p10_p90: 'P10–P90 coverage',
  objective_reconstruction: 'Objective reconstruction drift',
}

/**
 * Validation quality recorded on the artifact. Error metrics have no universal "good" value, so
 * they are shown neutrally in the target unit; only interval coverage is judged, against its
 * nominal 80%.
 */
export function QualityPanel({ artifact, units = '', residuals, uncertainty, className }: QualityPanelProps) {
  const metrics = Object.entries(artifact.quality_summary ?? {})
  const coverage = metrics.find(([name]) => name === 'coverage_p10_p90')?.[1]
  const res = payloadOf<ResidualsPayload>(residuals)
  const unc = payloadOf<UncertaintyPayload>(uncertainty)
  const details: Array<[string, string]> = [
    ...metrics
      .filter(([name]) => name !== 'coverage_p10_p90')
      .map(([name, info]): [string, string] => [
        LABELS[name] ?? humanize(name),
        name === 'objective_reconstruction' ? `€${info.value.toFixed(4)}` : formatQuantity(info.value, name === 'mae' || name === 'rmse' ? units : ''),
      ]),
    ...(res?.summary?.mean_error != null ? [['Mean error (bias)', formatQuantity(res.summary.mean_error, units)] as [string, string]] : []),
    ...(res?.summary?.max_abs_error != null ? [['Largest miss', formatQuantity(res.summary.max_abs_error, units)] as [string, string]] : []),
    ...(unc?.summary?.mean_interval_width != null ? [['Mean band width', formatQuantity(unc.summary.mean_interval_width, units)] as [string, string]] : []),
    ...(res?.series?.length ? [['Validation steps', String(res.series.length)] as [string, string]] : []),
  ]

  return (
    <Card className={cn('flex flex-col gap-4 p-5', className)}>
      <Text variant="eyebrow" tone="muted">Validation quality</Text>

      {metrics.length === 0 && details.length === 0 ? (
        <EmptyState variant="dashed" size="compact" title="No quality metrics recorded" className="flex-1" />
      ) : (
        <>
          {coverage && (() => {
            const calibrated = Math.abs(coverage.value - NOMINAL_COVERAGE) <= 0.05
            return (
              <div className="flex flex-col gap-1.5">
                <div className="flex items-baseline justify-between gap-2">
                  <Text variant="eyebrow" size="xs" tone="muted">{LABELS.coverage_p10_p90}</Text>
                  <Text mono size="sm" weight="medium" tone={calibrated ? 'success' : 'warning'}>{Math.round(coverage.value * 100)}%</Text>
                </div>
                <Progress value={Math.min(Math.max(coverage.value * 100, 0), 100)} variant={calibrated ? 'success' : 'warning'} size="sm" aria-label={LABELS.coverage_p10_p90} />
                <Text size="xs" tone="muted">
                  {calibrated ? 'Close to the nominal 80%' : coverage.value > NOMINAL_COVERAGE ? 'Above the nominal 80% — band wider than needed' : 'Below the nominal 80% — band too narrow'}
                </Text>
              </div>
            )
          })()}
          <dl className="flex flex-col gap-2">
            {details.map(([label, value]) => (
              <div key={label} className="flex items-baseline justify-between gap-2 border-b border-dashed border-(--border-subtle) pb-2">
                <Text as="dt" variant="eyebrow" size="xs" tone="muted">{label}</Text>
                <Text as="dd" mono size="sm" weight="medium" tone="default">{value}</Text>
              </div>
            ))}
          </dl>
        </>
      )}

      <dl className="mt-auto flex flex-col gap-1 border-t border-(--border-subtle) pt-3">
        <div className="flex justify-between gap-2">
          <Text as="dt" variant="eyebrow" size="xs" tone="muted">Provider</Text>
          <Text as="dd" mono size="xs" tone="soft">{artifact.provider}</Text>
        </div>
        <div className="flex justify-between gap-2">
          <Text as="dt" variant="eyebrow" size="xs" tone="muted">Method version</Text>
          <Text as="dd" mono size="xs" tone="soft">{artifact.method_version}</Text>
        </div>
      </dl>
    </Card>
  )
}
