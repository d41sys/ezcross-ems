'use client'

import { useEffect, useMemo, useState, useCallback } from 'react'
import { useSearchParams } from 'next/navigation'
import Link from 'next/link'
import { Download, GitCompare } from '@/components/ui/solar-icons'
import {
  Button, Card, CardContent, CardDescription, CardHeader, CardTitle, EmptyState, Text,
  Alert, Table, TableBody, TableCell, TableHead, TableHeader, TableRow, Badge,
} from '@/components/ui'
import { computeBaselineDelta } from '@/components/charts/comparison-kpi-table'
import { getExperiment, haveSameEnergyPrices, type Experiment } from '@/lib/api/experiments'

const METRIC_LABELS: Record<string, string> = {
  mae: 'MAE', rmse: 'RMSE', mape: 'MAPE %', smape: 'sMAPE %', wape: 'WAPE %', r2: 'R²',
  pinball: 'Pinball', crps: 'CRPS', coverage: 'Coverage %',
  total_cost_eur: 'Energy cost €', peak_reduction_pct: 'Peak red. %',
  self_sufficiency_pct: 'Self-suff. %', self_consumption_pct: 'Self-cons. %',
  grid_import_kwh: 'Grid import kWh', grid_export_kwh: 'Grid export kWh', peak_import_kw: 'Peak import kW',
  pv_generation_kwh: 'PV generation kWh', aggregator_margin_eur: 'Margin €',
  battery_saving_eur: 'Battery saving €',
}

/** The best value of these is the lowest one, of all others the highest. */
const LOWER_IS_BETTER = new Set([
  'mae', 'rmse', 'mape', 'smape', 'wape', 'wql', 'pinball', 'crps',
  'grid_import_kwh', 'peak_import_kw', 'pv_curtailed_kwh', 'co2_kg',
  'prosumer_bill', 'prosumer_bill_eur', 'total_cost_eur',
])

/**
 * No value of these is the best one: they describe the setup, or are right at a target. Coverage
 * should be near the width of its band, not as high as possible. The customers of an aggregator
 * save at its tariff, others at the prices of the run.
 */
const NEVER_BEST = new Set([
  'coverage', 'grid_export_kwh', 'pv_generation_kwh', 'bess_cycles',
  'bill_baseline', 'bill_baseline_eur', 'battery_saving_eur', 'coordination_savings_eur',
])

/** The value under the label of its metric: coverage is stored as a fraction. */
function metricValue(experiment: Experiment, key: string): number | null {
  const value = experiment.results?.metrics[key]
  if (typeof value !== 'number') return null
  return key === 'coverage' ? value * 100 : value
}

function MetricBadge({
  value,
  best,
  delta
}: {
  value: number
  best: boolean
  delta?: string
}) {
  return (
    <div className="flex flex-col items-start">
      <Text
        size="sm"
        mono
        weight={best ? 'bold' : 'normal'}
        className={best ? 'text-(--accent-text)' : 'text-(--text-default)'}
      >
        {value.toFixed(4)}
        {best && <Text as="span" size="xs" tone="success" className="ml-1">★</Text>}
      </Text>
      {delta && !best && (
        <Text size="sm" mono tone="soft">
          {delta}
        </Text>
      )}
    </div>
  )
}

interface CompareExperimentsClientProps {
  token: string
}

export function CompareExperimentsClient({ token }: CompareExperimentsClientProps) {
  const searchParams = useSearchParams()
  const rawIds = searchParams.get('ids') ?? ''
  const ids = useMemo(
    () => rawIds.split(',').map(Number).filter(n => !Number.isNaN(n) && n > 0),
    [rawIds],
  )

  const [experiments, setExperiments] = useState<Experiment[]>([])
  const [error, setError] = useState<string | null>(null)
  const [fetched, setFetched] = useState(false)

  // Loading: true only while actively fetching experiment data
  const loading = !fetched && ids.length > 0 && !error

  useEffect(() => {
    if (!token || ids.length === 0) return

    let mounted = true
    void Promise.all(ids.map(id => getExperiment(id, token)))
      .then(results => {
        if (mounted) {
          setExperiments(results.filter(Boolean))
          setFetched(true)
        }
      })
      .catch(() => {
        if (mounted) {
          setError('Failed to load experiments.')
          setFetched(true)
        }
      })
    return () => {
      mounted = false
    }
  }, [ids, token])

  // Collect all metric keys present across all experiments.
  const metricKeys = useMemo(() => {
    const keys = new Set<string>()
    for (const exp of experiments) {
      Object.keys(exp.results?.metrics ?? {}).forEach(k => keys.add(k))
    }
    return [...keys]
  }, [experiments])

  const samePrices = haveSameEnergyPrices(experiments)

  const bestValue = useCallback((key: string): number | null => {
    if (key === 'total_cost_eur' && !samePrices) return null
    const values = experiments.map(e => metricValue(e, key)).filter(v => v !== null)
    if (values.length === 0 || NEVER_BEST.has(key)) return null
    return LOWER_IS_BETTER.has(key) ? Math.min(...values) : Math.max(...values)
  }, [experiments, samePrices])

  const tableData = useMemo(() => ({
    headers: [
      { key: 'metric', content: 'Metric', sortable: false },
      ...experiments.map((exp, _i) => ({
        key: `exp-${exp.id}`,
        content: (
          <div key={exp.id} className="flex flex-col">
            <Text weight="medium">{exp.name || `Experiment ${exp.id}`}</Text>
            <Text size="sm" tone="soft">{exp.algorithmIds.join(', ')}</Text>
          </div>
        ),
        sortable: false,
      })),
    ],
    rows: metricKeys.map(key => {
      const best = bestValue(key)

      return [
        <Text size="sm" tone="soft" key={key}>
          {METRIC_LABELS[key] ?? key}
        </Text>,
        ...experiments.map((exp, i) => {
          const val = metricValue(exp, key)
          if (val === null) {
            return <Text key={i} tone="soft">—</Text>
          }

          const delta = computeBaselineDelta(val, best, LOWER_IS_BETTER.has(key) ? 'lower' : 'higher', undefined, 4)

          return <MetricBadge key={i} value={val} best={val === best} delta={delta?.formatted} />
        }),
      ];
    }),
  }), [experiments, metricKeys, bestValue])

  function exportToCSV() {
    // Build CSV header
    const header = ['Metric', ...experiments.map(e => `${e.name || `Exp ${e.id}`} (${e.algorithmIds.join(',')})`)]

    // Build CSV rows
    const rows = metricKeys.map(key => {
      const label = METRIC_LABELS[key] ?? key
      const values = experiments.map(e => {
        return metricValue(e, key)?.toFixed(4) ?? ''
      })
      return [label, ...values]
    })

    // Convert to CSV string
    const csvContent = [header, ...rows]
      .map(row => row.map(cell => `"${cell}"`).join(','))
      .join('\n')

    // Download
    const blob = new Blob([csvContent], { type: 'text/csv;charset=utf-8;' })
    const link = document.createElement('a')
    const url = URL.createObjectURL(blob)
    link.setAttribute('href', url)
    link.setAttribute('download', `experiment-comparison-${ids.join('-')}.csv`)
    link.style.visibility = 'hidden'
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
  }

  return (
    <>
      {error && <Alert variant="danger" description={error} />}

      {!loading && ids.length === 0 && !error && (
        <EmptyState
          variant="dashed"
          icon={<GitCompare aria-hidden="true" />}
          title="Select experiments to compare"
          description={
            <>
              Add experiment IDs as a query parameter, e.g. <code className="text-numeric rounded bg-(--surface-subtle) px-1.5 py-0.5 text-xs text-(--text-soft)">?ids=1,2,3</code>
            </>
          }
        />
      )}

      {!loading && ids.length > 0 && experiments.length === 0 && !error && (
        <EmptyState
          variant="dashed"
          icon={<GitCompare aria-hidden="true" />}
          title="No matching experiments"
          description="The provided IDs did not match any experiments. Check that the IDs are correct and try again."
        />
      )}
      {!loading && experiments.length > 0 && (
        <div className="flex flex-col gap-6">
          {/* Experiment chips */}
          <div className="flex flex-wrap gap-2">
            {experiments.map(exp => (
              <Link
                key={exp.id}
                href={`/experiments/${exp.id}/results`}
                className="rounded-md no-underline transition-colors duration-150 focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background"
              >
                <Badge variant="info" size="sm">
                  <Text as="span" mono>#{exp.id}</Text> · {exp.name || exp.algorithmIds.join(',')}
                </Badge>
              </Link>
            ))}
          </div>

          {/* Summary insights */}
          {experiments.length >= 2 && (
            <Card>
              <CardContent className="px-4 py-3">
                <div className="flex items-start gap-3">
                  <div className="flex-1">
                    <Text size="sm" weight="medium">
                      Comparison insights
                    </Text>
                    <Text size="sm" className="mt-1">
                      Comparing <Text as="span" mono>{experiments.length}</Text> experiments across <Text as="span" mono>{metricKeys.length}</Text> metrics.
                      Best values are marked with ★ and percentage differences show how much each experiment trails the leader.
                    </Text>
                  </div>
                </div>
              </CardContent>
            </Card>
          )}

          {/* Metrics leaderboard */}
          <Card as="section">
            <CardHeader
              action={
                experiments.length > 0 ? (
                  <Button
                    type="button"
                    onClick={exportToCSV}
                    variant="secondary"
                    size="sm"
                  >
                    <Download className="size-3.5" />
                    Export CSV
                  </Button>
                ) : undefined
              }
            >
              <CardTitle className="flex items-center gap-2">
                <GitCompare className="size-5 text-(--text-muted)" aria-hidden="true" />
                Metrics comparison
              </CardTitle>
              <CardDescription>
                ★ = best value for that metric. Lower is better for forecast errors, costs, bills, grid and peak import, curtailment and CO₂; higher is better for the rest. Coverage, savings, grid export, PV generation and battery cycles have no best value.
                {metricKeys.includes('total_cost_eur') && !samePrices && ' These runs had different energy prices, or are from before all algorithms got the same ones, so no energy cost is marked as the best.'}
              </CardDescription>
            </CardHeader>
            <CardContent>
            <Table>
              <TableHeader>
                <TableRow>
                  {tableData.headers.map((h) => <TableHead key={h.key}>{h.content}</TableHead>)}
                </TableRow>
              </TableHeader>
              <TableBody>
                {tableData.rows.map((row, i) => (
                  <TableRow key={i}>
                    {row.map((cell, j) => <TableCell key={j}>{cell}</TableCell>)}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            </CardContent>
          </Card>
        </div>
      )}
    </>
  )
}
