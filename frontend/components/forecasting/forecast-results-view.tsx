'use client'

import { useMemo } from 'react'
import { BarChart3 } from '@/components/ui/solar-icons'
import {
  Alert,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  ChartCard,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui'
import { EnergyTimeSeriesChart, inferSamplesPerDay } from '@/components/charts/energy-time-series-chart'
import { forecastSeries } from '@/components/charts/forecast-series'
import { KpiStrip } from './results/kpi-strip'
import type { DriftReport, Experiment, ExperimentResults } from '@/lib/api/experiments'
import { formatDate, formatNumber } from '@/lib/formatters'
import { ForecastDataCard } from './results/forecast-data-card'
import { ModelDriftCard } from './results/model-drift-card'
import { RunDetails } from './results/run-details'
import {
  FORECAST_METRICS,
  METRIC_ORDER,
  computeForecastMetrics,
  computeSeasonalNaiveBaseline,
  computeSkillScores,
  findInferenceFallback,
  meanAbsActual,
  normalizeForecastRows,
  pointsFromLegacyChart,
  pointsFromRows,
  seasonalNaiveLabel,
} from './results/run-data'

export interface ForecastResultsViewProps {
  experiment: Experiment
  results: ExperimentResults
  drift?: DriftReport | null
  /** The drift report could not be read. */
  driftFailed?: boolean
  /** Unit of the forecast target (kW, EUR/MWh…). */
  unit?: string
}

/** Metric ids of five letters or fewer are acronyms (MAE, RMSE, CRPS, R2); longer ones are words (Coverage, Pinball). */
const metricLabel = (key: string) => (key.length <= 5 ? key.toUpperCase() : key.charAt(0).toUpperCase() + key.slice(1))

/** Result tab of a completed forecast run: KPIs, forecast + error chart, dataset, drift, backtest and run evidence. */
export function ForecastResultsView({ experiment, results, drift, driftFailed = false, unit = 'kW' }: ForecastResultsViewProps) {
  const rows = useMemo(() => normalizeForecastRows(results.forecastRows), [results.forecastRows])
  const points = useMemo(
    () => (rows.length > 0 ? pointsFromRows(rows) : pointsFromLegacyChart(results.chartData)),
    [results.chartData, rows],
  )
  const dayCount = useMemo(() => new Set(points.map((p) => p.day)).size, [points])
  // Old runs saved a single day of chart data for multi-day horizons; that chart would misrepresent the forecast.
  const legacyTruncated = rows.length === 0 && points.length > 0 && (experiment.forecastHorizonDays ?? 1) > dayCount
  const showChart = points.length > 0 && !legacyTruncated

  const metrics = useMemo(() => {
    const computed = points.length > 0 ? computeForecastMetrics(points) : {}
    return { ...(results.metrics ?? {}), ...computed }
  }, [points, results.metrics])
  const seasonalBaseline = useMemo(() => computeSeasonalNaiveBaseline(points), [points])
  const skillScores = useMemo(
    () => (seasonalBaseline ? computeSkillScores(metrics, seasonalBaseline.metrics) : null),
    [metrics, seasonalBaseline],
  )
  const scale = useMemo(() => meanAbsActual(points), [points])
  const fallback = findInferenceFallback(results)

  const labels = useMemo(() => points.map((p) => p.t), [points])
  // One chart: actual, dashed forecast, the P10–P90 band and the per-step error as bars from zero.
  const series = useMemo(
    () =>
      forecastSeries({
        actual: points.map((p) => p.actual),
        forecast: points.map((p) => p.forecasted),
        lower: points.some((p) => p.p10 != null) ? points.map((p) => p.p10) : [],
        upper: points.some((p) => p.p90 != null) ? points.map((p) => p.p90) : [],
        unit,
        error: true,
      }),
    [points, unit],
  )
  const startDate = rows.length > 0 ? new Date(rows[0].timestamp) : undefined
  const kpis = METRIC_ORDER.filter((key) => typeof metrics[key] === 'number' && Number.isFinite(metrics[key]))

  const backtest = results.backtest

  return (
    <div className="flex flex-col gap-3">
      {fallback && (
        <Alert
          variant="warning"
          title="Baseline result"
          description={`The selected model (${fallback.algorithm}) did not run, so these metrics come from a seasonal-naive baseline, not the trained model.${fallback.reason ? ` Reason: ${fallback.reason}.` : ''} Re-run the task to get a real model forecast.`}
        />
      )}

      <Card className="overflow-hidden">
        <KpiStrip
          skillScores={skillScores}
          baselineLabel={seasonalBaseline ? seasonalNaiveLabel(seasonalBaseline.lagSteps) : undefined}
          unit={unit}
          items={kpis.map((key) => {
            const meta = FORECAST_METRICS[key]
            const value = metrics[key]
            return {
              label: meta.label,
              sub: meta.sub,
              value: meta.format(value),
              unit: meta.unit === 'target' ? unit : meta.unit,
              icon: meta.icon,
              tone: meta.tone(value, scale),
            }
          })}
        />
      </Card>

      {legacyTruncated && (
        <Alert
          variant="danger"
          description={`This saved result contains only ${dayCount} day(s) of legacy forecast chart data, although the run requested ${experiment.forecastHorizonDays} day(s). The old one-day chart is hidden because it is not a valid ${experiment.forecastHorizonDays}-day forecast. Re-run to generate the full hourly output.`}
        />
      )}

      {showChart && (
        <ChartCard
          title="Forecast vs actual"
          description={`${dayCount}-day validation window · dashed = forecast · shaded band = P10–P90 interval · bars = error (forecast − actual)`}
          height={420}
        >
          <EnergyTimeSeriesChart
            labels={labels}
            series={series}
            samplesPerDay={inferSamplesPerDay(labels)}
            startDate={startDate}
            className="h-full min-h-0 flex-1 rounded-lg border-0 bg-transparent p-0"
          />
        </ChartCard>
      )}

      {rows.length > 0 && <ForecastDataCard rows={rows} fileName={`forecast-run-${experiment.id}`} />}

      {drift && (
        <ModelDriftCard
          drift={drift}
          experimentId={experiment.id}
          fallbackMae={typeof metrics.mae === 'number' ? metrics.mae : undefined}
          unit={unit}
          rowCount={points.length}
        />
      )}

      {driftFailed && (
        <Alert
          variant="warning"
          title="Model drift could not be loaded"
          description="Whether the model still forecasts as well as before is not known here. Reload the page to try again."
        />
      )}

      {backtest && backtest.perFold.length > 0 && (
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="flex items-center gap-2">
              <BarChart3 className="size-4 text-(--text-soft)" aria-hidden="true" />
              Rolling-origin backtest
            </CardTitle>
            <CardDescription>
              {backtest.folds} fold{backtest.folds === 1 ? '' : 's'} · horizon {backtest.horizon} steps · stride {backtest.stride} · {backtest.mode}
              {backtest.truncated ? ' · truncated' : ''}
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            <KpiStrip
              className="border-y border-(--border-subtle)"
              items={Object.entries(backtest.aggregate).map(([key, agg]) => ({
                label: metricLabel(key),
                value: formatNumber(agg.mean, 4),
                sub: `± ${formatNumber(agg.std, 4)}`,
              }))}
            />
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Fold</TableHead>
                  <TableHead>Origin</TableHead>
                  {Object.keys(backtest.perFold[0].metrics).map((key) => (
                    <TableHead key={key} numeric>{metricLabel(key)}</TableHead>
                  ))}
                </TableRow>
              </TableHeader>
              <TableBody>
                {backtest.perFold.map((fold) => (
                  <TableRow key={fold.foldIndex}>
                    <TableCell numeric className="text-left">#{fold.foldIndex + 1}</TableCell>
                    <TableCell numeric className="text-left">{fold.originTimestamp ? formatDate(fold.originTimestamp, 'short') : `idx ${fold.foldIndex}`}</TableCell>
                    {Object.keys(backtest.perFold[0].metrics).map((key) => (
                      <TableCell key={key} numeric>{formatNumber(fold.metrics[key], 4)}</TableCell>
                    ))}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      )}

      <RunDetails experiment={experiment} results={results} />
    </div>
  )
}
