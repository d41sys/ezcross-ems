'use client'

import { useState, useRef } from 'react'
import { useSession } from 'next-auth/react'
import {
  Alert,
  AlertDescription,
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  Checkbox,
  FieldLabel,
  Text,
} from '@/components/ui'
import { RefreshCw, Download, ImageDown } from '@/components/ui/solar-icons'
import { ComparisonTable } from './comparison-table'
import { OverlaidTimeSeriesChart } from './overlaid-time-series-chart'
import type { OverlaidTimeSeriesChartHandle } from './overlaid-time-series-chart'
import { compareAlgorithms } from '@/lib/api/algorithm-comparison'
import { useChartTheme } from '@/hooks/use-chart-theme'
import type { 
  AlgorithmComparisonRequest, 
  AlgorithmComparisonResponse,
} from '@/lib/api/algorithm-comparison'

interface AlgorithmComparisonDashboardProps {
  simulationId: number
  availableAlgorithms: string[]
}

export function AlgorithmComparisonDashboard({
  simulationId,
  availableAlgorithms,
}: AlgorithmComparisonDashboardProps) {
  const { data: session } = useSession()
  const [selectedAlgorithms, setSelectedAlgorithms] = useState<Set<string>>(
    new Set(['rule_based', 'sac', 'ppo'])
  )
  const [comparisonResults, setComparisonResults] = useState<AlgorithmComparisonResponse | null>(null)
  const [isRunning, setIsRunning] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const chartRef = useRef<OverlaidTimeSeriesChartHandle>(null)
  const chartTheme = useChartTheme()

  const toggleAlgorithm = (name: string) => {
    const newSelected = new Set(selectedAlgorithms)
    if (newSelected.has(name)) {
      newSelected.delete(name)
    } else {
      newSelected.add(name)
    }
    setSelectedAlgorithms(newSelected)
  }

  const runComparison = async () => {
    if (selectedAlgorithms.size < 2) {
      setError('Select at least 2 algorithms to compare')
      return
    }

    if (!session?.user?.accessToken) {
      setError('Authentication required')
      return
    }

    setIsRunning(true)
    setError(null)

    try {
      const request: AlgorithmComparisonRequest = {
        algorithms: Array.from(selectedAlgorithms),
        timeout_seconds: 300, // 5 minutes max
      }

      const results = await compareAlgorithms(
        session.user.accessToken,
        simulationId,
        request
      )
      setComparisonResults(results)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Comparison failed')
    } finally {
      setIsRunning(false)
    }
  }

  const exportResults = () => {
    if (!comparisonResults) return
    
    // CSV export
    const headers = ['Algorithm', 'Cost (€)', 'Runtime (s)', 'Violations', 'Self-consumption (%)', 'Self-sufficiency (%)']
    const rows = comparisonResults.algorithms.map(r => [
      r.name,
      r.cost_eur?.toFixed(2) ?? '-',
      r.solve_time_s?.toFixed(2) ?? '-',
      r.violations?.toString() ?? '-',
      r.self_consumption_pct?.toFixed(1) ?? '-',
      r.self_sufficiency_pct?.toFixed(1) ?? '-',
    ])
    
    const csvContent = [
      headers.join(','),
      ...rows.map(row => row.join(','))
    ].join('\n')
    
    const blob = new Blob([csvContent], { type: 'text/csv;charset=utf-8;' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `algorithm-comparison-sim-${simulationId}.csv`
    link.click()
    URL.revokeObjectURL(url)
  }

  const exportChartPng = () => {
    chartRef.current?.exportToPNG()
  }

  // Canvas colours resolved from DS tokens (theme-aware).
  const algorithmColors: Record<string, string> = {
    rule_based: chartTheme.status.gray,
    milp: chartTheme.status.blue,
    sac: chartTheme.status.green,
    ppo: chartTheme.warning,
    qmix: chartTheme.status.emerald,
    hybrid_milp: chartTheme.status.pink,
  }

  // Prepare overlaid chart data
  const chartAlgorithms = comparisonResults?.algorithms
    .filter(r => r.status !== 'error')
    .map(r => ({
      name: r.name,
      data: r.metadata?.hourly_cost_eur || [],
      color: algorithmColors[r.name] ?? chartTheme.status.gray,
    })) || []

  return (
    <div className="space-y-6">
      {/* Algorithm Selection */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            Select algorithms to compare
            <Badge variant="neutral"><Text as="span" mono className="text-numeric">{selectedAlgorithms.size}</Text> selected</Badge>
          </CardTitle>
        </CardHeader>
        <CardContent>
          <div className="flex flex-wrap gap-4">
            {availableAlgorithms.map(name => {
              const isSelected = selectedAlgorithms.has(name)
              
              return (
                <div
                  key={name}
                  className="flex items-center gap-2"
                >
                  <Checkbox
                    id={`algo-${name}`}
                    checked={isSelected}
                    onCheckedChange={() => toggleAlgorithm(name)}
                  />
                  <FieldLabel
                    htmlFor={`algo-${name}`}
                    className="flex items-center gap-2 cursor-pointer"
                  >
                    <div
                      className="size-3 rounded-full"
                      style={{ backgroundColor: algorithmColors[name] ?? chartTheme.status.gray }}
                      aria-hidden="true"
                    />
                    <Text as="span" size="sm" weight="medium">
                      {name.replace('_', ' ')}
                    </Text>
                  </FieldLabel>
                </div>
              )
            })}
          </div>

          <div className="mt-4 flex items-center gap-4">
            <Button 
              onClick={runComparison}
              disabled={isRunning || selectedAlgorithms.size < 2 || !session?.user?.accessToken}
              size="lg"
              loading={isRunning}
            >
              {isRunning ? (
                'Running comparison…'
              ) : (
                <>
                  <RefreshCw className="h-4 w-4" data-icon="inline-start" aria-hidden="true" />
                  Run comparison
                </>
              )}
            </Button>

            {comparisonResults && (
              <>
                <Button variant="outline" onClick={exportResults}>
                  <Download className="h-4 w-4" data-icon="inline-start" aria-hidden="true" />
                  Export CSV
                </Button>
                <Button variant="outline" onClick={exportChartPng}>
                  <ImageDown className="h-4 w-4" data-icon="inline-start" aria-hidden="true" />
                  Export chart PNG
                </Button>
              </>
            )}
          </div>

          {error && (
            <Alert variant="danger" className="mt-4">
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
        </CardContent>
      </Card>

      {/* Results */}
      {comparisonResults && (
        <>
          {/* Comparison Table */}
          <ComparisonTable
            results={comparisonResults.algorithms}
            selectedAlgorithms={selectedAlgorithms}
          />

          {/* Overlaid Chart */}
          {chartAlgorithms.length >= 2 && (
            <OverlaidTimeSeriesChart
              ref={chartRef}
              algorithms={chartAlgorithms}
              hours={comparisonResults.algorithms[0]?.metadata?.hourly_cost_eur 
                ? Array.from({ length: comparisonResults.algorithms[0].metadata.hourly_cost_eur.length }, (_, i) => i)
                : []
              }
              title="Cost over time (EUR/hour)"
              yAxisLabel="Cost (€)"
              xAxisLabel="Hour"
            />
          )}

          {/* Problem Summary */}
          {comparisonResults.problem_summary && (
            <Card>
              <CardHeader>
                <CardTitle>Problem summary</CardTitle>
              </CardHeader>
              <CardContent>
                <dl className="grid grid-cols-3 gap-4">
                  {[
                    { label: 'Horizon', value: `${comparisonResults.problem_summary.horizon_hours} h` },
                    { label: 'Assets', value: comparisonResults.problem_summary.num_assets },
                    { label: 'Grid limit', value: `${comparisonResults.problem_summary.grid_limit_kw} kW` },
                  ].map((item) => (
                    <div key={item.label} className="flex flex-col gap-1">
                      <Text as="dt" variant="eyebrow">{item.label}</Text>
                      <Text as="dd" size="sm" weight="medium" mono>{item.value}</Text>
                    </div>
                  ))}
                </dl>
              </CardContent>
            </Card>
          )}
        </>
      )}
    </div>
  )
}
