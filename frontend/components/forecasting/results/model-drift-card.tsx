'use client'

import { Activity } from '@/components/ui/solar-icons'
import { Badge, Card, CardContent, CardDescription, CardHeader, CardTitle, EmptyState, Text } from '@/components/ui'
import { EnergyTimeSeriesChart } from '@/components/charts/energy-time-series-chart'
import type { DriftReport } from '@/lib/api/experiments'
import { formatDate, formatNumber } from '@/lib/formatters'
import { cn } from '@/lib/utils'

const VERDICT = {
  stable: { badge: 'success', label: 'Stable' },
  warning: { badge: 'warning', label: 'Watch' },
  drift: { badge: 'danger', label: 'Drifting' },
} as const

/** PSI bands: < 0.1 stable, 0.1–0.25 watch, > 0.25 drift. The bar ends at 0.5. */
const PSI_MAX = 0.5
const BANDS = [
  { to: 0.1, label: 'Stable', className: 'bg-(--success-solid)' },
  { to: 0.25, label: 'Watch', className: 'bg-(--warning-solid)' },
  { to: PSI_MAX, label: 'Drift', className: 'bg-(--danger-solid)' },
]

export interface ModelDriftCardProps {
  drift: DriftReport
  /** This run, highlighted in the accuracy trend. */
  experimentId: number
  /** This run's MAE when the trend has no entry for it. */
  fallbackMae?: number
  unit: string
  /** Validation rows of this run; PSI needs at least 20 (below that the backend reports 0 / "stable"). */
  rowCount: number
  className?: string
}

/** Minimum validation rows the backend needs before PSI means anything (`forecast_drift.py`). */
const MIN_PSI_ROWS = 20

/**
 * Model drift in two plain questions: did the error pattern shift inside this run's validation
 * window (PSI of first-half vs second-half residuals), and how does accuracy move across runs.
 */
export function ModelDriftCard({ drift, experimentId, fallbackMae, unit, rowCount, className }: ModelDriftCardProps) {
  // Too few rows: the backend still answers psi=0 / 'stable', which would be a false all-clear.
  const insufficient = rowCount < MIN_PSI_ROWS || /not enough data/i.test(drift.message)
  const verdict = VERDICT[drift.driftVerdict]
  const trend = drift.accuracyTrend
  const markerLeft = `${(Math.min(Math.max(drift.psi, 0), PSI_MAX) / PSI_MAX) * 100}%`
  // Prefer the MAE computed directly from this run's displayed validation points so this figure always agrees with the top KPI strip.
  const thisMae = fallbackMae ?? trend.find((p) => p.experimentId === experimentId)?.mae
  const earlier = trend.filter((p) => p.experimentId !== experimentId && p.mae != null)
  const earlierMae = earlier.length > 0 ? earlier.reduce((sum, p) => sum + (p.mae as number), 0) / earlier.length : null

  return (
    <Card className={className}>
      <CardHeader
        className="pb-4"
        action={
          insufficient ? (
            <Badge variant="neutral" size="sm">Not enough data</Badge>
          ) : (
            <Badge variant={verdict.badge} size="sm" dot>{verdict.label}</Badge>
          )
        }
      >
        <CardTitle className="flex items-center gap-2">
          <Activity className="size-4 text-(--text-soft)" aria-hidden="true" />
          Model drift
        </CardTitle>
        <CardDescription>Is the model still as accurate as when it was validated?</CardDescription>
      </CardHeader>
      <CardContent className="grid grid-cols-1 gap-8 lg:grid-cols-12">
        <section aria-label="Error shift inside this run" className="flex flex-col gap-4 lg:col-span-5">
          <div className="flex flex-col gap-1">
            <Text size="sm" weight="semibold">Error shift in this run</Text>
            <Text size="xs" tone="muted" leading="relaxed">
              Compares the forecast errors in the first and second half of the validation window (population
              stability index). A low value means the model misses the same way throughout.
            </Text>
          </div>

          {insufficient ? (
            <Text size="sm" tone="soft" className="rounded-md border border-dashed border-(--border-default) px-3 py-2.5">
              Not enough validation rows to judge drift ({rowCount} of at least {MIN_PSI_ROWS}). Run the task on a longer window.
            </Text>
          ) : (
            <>
              <div className="flex items-baseline gap-2">
                <Text as="span" className="text-2xl font-semibold tabular-nums text-(--text-default)">
                  {formatNumber(drift.psi, 3)}
                </Text>
                <Text as="span" size="xs" tone="muted">PSI · {drift.message}</Text>
              </div>

              <div className="flex flex-col gap-1.5" aria-hidden="true">
                <div className="relative flex h-2 gap-0.5">
                  {BANDS.map((band, i) => (
                    <div
                      key={band.label}
                      className={cn('h-full rounded-xs opacity-70', band.className)}
                      style={{ flexBasis: `${((band.to - (BANDS[i - 1]?.to ?? 0)) / PSI_MAX) * 100}%` }}
                    />
                  ))}
                  <div
                    className="absolute top-1/2 size-3.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-(--surface-bg) bg-(--text-default)"
                    style={{ left: markerLeft }}
                  />
                </div>
                <div className="flex">
                  {BANDS.map((band, i) => (
                    <Text
                      key={band.label}
                      as="span"
                      size="2xs"
                      tone="muted"
                      style={{ flexBasis: `${((band.to - (BANDS[i - 1]?.to ?? 0)) / PSI_MAX) * 100}%` }}
                    >
                      {band.label} {i === 0 ? '< 0.1' : i === 1 ? '0.1–0.25' : '> 0.25'}
                    </Text>
                  ))}
                </div>
              </div>
            </>
          )}

          <div className="grid grid-cols-2 gap-4 border-t border-(--border-subtle) pt-4">
            <div className="flex flex-col gap-0.5">
              <Text variant="eyebrow" className="text-eyebrow-sm">This run MAE</Text>
              <Text size="sm" weight="semibold" className="tabular-nums">
                {thisMae != null ? `${formatNumber(thisMae, 2)} ${unit}` : '—'}
              </Text>
            </div>
            <div className="flex flex-col gap-0.5">
              <Text variant="eyebrow" className="text-eyebrow-sm">Earlier runs (avg)</Text>
              <Text size="sm" weight="semibold" className="tabular-nums">
                {earlierMae != null ? `${formatNumber(earlierMae, 2)} ${unit}` : '—'}
              </Text>
            </div>
          </div>
        </section>

        <section aria-label="Accuracy across runs" className="flex min-w-0 flex-col gap-3 lg:col-span-7">
          <div className="flex flex-col gap-1">
            <Text size="sm" weight="semibold">Accuracy across runs</Text>
            <Text size="xs" tone="muted">
              MAE and RMSE of every run of this task, oldest first. Lower is better; a rising line means drift.
            </Text>
          </div>
          {trend.length > 1 ? (
            <div className="h-56">
              <EnergyTimeSeriesChart
                labels={trend.map((p) => `#${p.experimentId} · ${formatDate(p.createdAt, 'short')}`)}
                series={[
                  { id: 'mae', label: 'MAE', unit, axis: 'power', color: 'var(--series-cat-1)', values: trend.map((p) => p.mae ?? Number.NaN) },
                  { id: 'rmse', label: 'RMSE', unit, axis: 'power', color: 'var(--series-cat-2)', dashed: true, fillOpacity: 0, values: trend.map((p) => p.rmse ?? Number.NaN) },
                ]}
                className="h-full min-h-0 rounded-lg border-0 bg-transparent p-0"
              />
            </div>
          ) : (
            <EmptyState
              size="compact"
              variant="dashed"
              icon={<Activity />}
              title="One run so far"
              description="The trend appears once this task has run again."
            />
          )}
        </section>
      </CardContent>
    </Card>
  )
}
