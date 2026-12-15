import type { LucideIcon } from '@/components/ui/solar-icons'
import { Braces, Minus, Percent, Rows3, Target, TrendingDown } from '@/components/ui/solar-icons'
import type { CardStatTone } from '@/components/ui'
import type { Experiment, ExperimentResults } from '@/lib/api/experiments'
import { formatNumber } from '@/lib/formatters'

/* Pure transforms for one forecast run: result rows → chart/table data, metrics and their tones. */

export type ForecastRecord = Record<string, number | string | null>

export type ForecastDataRow = ForecastRecord & {
  timestamp: string
  actual: number
  forecasted: number
}

/** One sample of the forecast chart. `t` is the axis label, ending in HH:MM so the chart can page by day. */
export interface ForecastPoint {
  t: string
  day: number
  actual: number
  forecasted: number
  p10?: number
  p90?: number
}

function isForecastDataRow(point: ForecastRecord): point is ForecastDataRow {
  return typeof point.timestamp === 'string' && typeof point.forecasted === 'number' && typeof point.actual === 'number'
}

/** Rows in either the current (`timestamp/forecasted`) or Rebase (`validTime/forecast`) shape; others are dropped. */
export function normalizeForecastRows(rows: ForecastRecord[] | undefined): ForecastDataRow[] {
  if (!rows) return []
  const out: ForecastDataRow[] = []
  for (const row of rows) {
    if (isForecastDataRow(row)) out.push(row)
    else if (typeof row.validTime === 'string' && typeof row.forecast === 'number' && typeof row.actual === 'number') {
      out.push({ ...row, timestamp: row.validTime, forecasted: row.forecast, actual: row.actual })
    }
  }
  return out
}

/** Chart points from full forecast rows: dated labels ("Mon, 01 Jul, 00:00") and a 1-based day index. */
export function pointsFromRows(rows: ForecastDataRow[]): ForecastPoint[] {
  const first = new Date(rows[0]?.timestamp ?? '').getTime()
  return rows.map((row, index) => {
    const date = new Date(row.timestamp)
    const valid = !Number.isNaN(date.getTime())
    const dayFromTime = valid && !Number.isNaN(first) ? Math.floor((date.getTime() - first) / 86_400_000) + 1 : undefined
    const day = typeof row.day === 'number' && row.day > 0 ? row.day : dayFromTime ?? Math.floor(index / 24) + 1
    return {
      t: valid
        ? date.toLocaleString('en-GB', { weekday: 'short', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false })
        : `D${day} ${String(index % 24).padStart(2, '0')}:00`,
      day,
      actual: row.actual,
      forecasted: row.forecasted,
      ...(typeof row.p10 === 'number' ? { p10: row.p10 } : {}),
      ...(typeof row.p90 === 'number' ? { p90: row.p90 } : {}),
    }
  })
}

/** Chart points from legacy `chartData` ("D1 00:00" / "00:00" labels). */
export function pointsFromLegacyChart(chartData: ExperimentResults['chartData'] | undefined): ForecastPoint[] {
  return (chartData ?? [])
    .filter((p): p is Record<string, number | string> & { t: string; forecasted: number; actual: number } =>
      typeof p.t === 'string' && typeof p.forecasted === 'number' && typeof p.actual === 'number',
    )
    .map((p) => ({
      t: p.t,
      day: typeof p.day === 'number' && p.day > 0 ? p.day : Number.parseInt(p.t.match(/^D(\d+)\s/)?.[1] ?? '1', 10),
      actual: p.actual,
      forecasted: p.forecasted,
      ...(typeof p.p10 === 'number' ? { p10: p.p10 } : {}),
      ...(typeof p.p90 === 'number' ? { p90: p.p90 } : {}),
    }))
}

/** Point-wise accuracy metrics over the validation window. */
export function computeForecastMetrics(data: ForecastPoint[]): Record<string, number> {
  const n = data.length
  if (n === 0) return {}
  const sq = data.reduce((a, d) => a + (d.actual - d.forecasted) ** 2, 0)
  const abs = data.reduce((a, d) => a + Math.abs(d.actual - d.forecasted), 0)
  const mean = data.reduce((a, d) => a + d.actual, 0) / n
  const ssTot = data.reduce((a, d) => a + (d.actual - mean) ** 2, 0)
  const mapeRows = data.filter((d) => Math.abs(d.actual) > 1e-6)
  const smapeRows = data.filter((d) => Math.abs(d.actual) + Math.abs(d.forecasted) > 1e-6)
  return {
    rmse: Math.sqrt(sq / n),
    mae: abs / n,
    r2: ssTot < 1e-10 ? 1 : 1 - sq / ssTot,
    mape: mapeRows.length > 0 ? (mapeRows.reduce((a, d) => a + Math.abs((d.actual - d.forecasted) / d.actual), 0) / mapeRows.length) * 100 : 0,
    smape: smapeRows.length > 0
      ? (smapeRows.reduce((a, d) => a + (2 * Math.abs(d.actual - d.forecasted)) / (Math.abs(d.actual) + Math.abs(d.forecasted)), 0) / smapeRows.length) * 100
      : 0,
  }
}

export interface SeasonalNaiveBaseline {
  metrics: Record<string, number>
  lagSteps: number
  evaluatedPoints: number
}

export interface SkillScores {
  /** Positive percentage means the model beats the seasonal-naive baseline on RMSE. */
  rmseSkillPct: number | null
  /** `modelMae - baselineMae`; negative means lower absolute error than the baseline. */
  maeDelta: number | null
  baselineRmse: number | null
  baselineMae: number | null
}

/**
 * Seasonal-naive baseline scored over the trailing window: for `i >= lagSteps`, predict
 * `points[i - lagSteps].actual` against `points[i].actual`. Defaults to 24 steps when at least
 * 48 points exist, otherwise 1-step persistence. Returns `null` when fewer than 2 points exist.
 */
export function computeSeasonalNaiveBaseline(
  points: ForecastPoint[],
  lagSteps?: number,
): SeasonalNaiveBaseline | null {
  if (points.length < 2) return null
  const resolvedLag = lagSteps ?? (points.length >= 48 ? 24 : 1)
  if (!Number.isInteger(resolvedLag) || resolvedLag < 1 || resolvedLag >= points.length) return null

  const tail: ForecastPoint[] = []
  for (let i = resolvedLag; i < points.length; i += 1) {
    tail.push({
      ...points[i],
      forecasted: points[i - resolvedLag].actual,
    })
  }
  if (tail.length === 0) return null

  return {
    metrics: computeForecastMetrics(tail),
    lagSteps: resolvedLag,
    evaluatedPoints: tail.length,
  }
}

/**
 * Relative RMSE skill score (%) and MAE delta against a named baseline.
 * Positive `rmseSkillPct` and negative `maeDelta` indicate improvement over the baseline.
 */
export function computeSkillScores(
  modelMetrics: Record<string, number>,
  baselineMetrics: Record<string, number>,
): SkillScores {
  const modelRmse =
    typeof modelMetrics.rmse === 'number' && Number.isFinite(modelMetrics.rmse) ? modelMetrics.rmse : null
  const baselineRmse =
    typeof baselineMetrics.rmse === 'number' && Number.isFinite(baselineMetrics.rmse) ? baselineMetrics.rmse : null
  const modelMae =
    typeof modelMetrics.mae === 'number' && Number.isFinite(modelMetrics.mae) ? modelMetrics.mae : null
  const baselineMae =
    typeof baselineMetrics.mae === 'number' && Number.isFinite(baselineMetrics.mae) ? baselineMetrics.mae : null

  const rmseSkillPct =
    modelRmse !== null && baselineRmse !== null && baselineRmse > 1e-12
      ? (1 - modelRmse / baselineRmse) * 100
      : null
  const maeDelta = modelMae !== null && baselineMae !== null ? modelMae - baselineMae : null

  return {
    rmseSkillPct,
    maeDelta,
    baselineRmse,
    baselineMae,
  }
}

export function seasonalNaiveLabel(lagSteps: number): string {
  if (lagSteps === 1) return 'vs 1-step persistence'
  if (lagSteps === 24) return 'vs 24h seasonal naive'
  return `vs ${lagSteps}-step seasonal naive`
}

/** A scored forecast step with its actual and (when the run has quantiles) its P10–P90 band. */
export interface ScoredStep {
  actual: number
  forecasted: number
  p10: number | null
  p90: number | null
}

/**
 * MAE, RMSE, sMAPE (as the engine's `point_metrics`) and WQL (GluonTS mean weighted quantile loss over
 * P10 / point forecast as P50 / P90, as the engine's `weighted_quantile_loss`) of the given steps, so a
 * result can be scored over any span of its test range. WQL is omitted without a band.
 */
export function scoreSteps(steps: ScoredStep[]): Record<string, number> {
  if (steps.length === 0) return {}
  const points = steps.map((s) => ({ t: '', day: 0, actual: s.actual, forecasted: s.forecasted }))
  const { mae, rmse, smape } = computeForecastMetrics(points)
  const out: Record<string, number> = { mae, rmse, smape }
  const banded = steps.every((s) => s.p10 != null && s.p90 != null)
  const scale = steps.reduce((a, s) => a + Math.abs(s.actual), 0)
  if (banded && scale > 1e-12) {
    const pinball = (level: number, pick: (s: ScoredStep) => number) =>
      steps.reduce((a, s) => {
        const error = s.actual - pick(s)
        return a + Math.max(level * error, (level - 1) * error)
      }, 0)
    const levels: [number, (s: ScoredStep) => number][] = [
      [0.1, (s) => s.p10 as number],
      [0.5, (s) => s.forecasted],
      [0.9, (s) => s.p90 as number],
    ]
    out.wql = levels.reduce((a, [level, pick]) => a + (2 * pinball(level, pick)) / scale, 0) / levels.length
  }
  return out
}

/** Mean absolute actual value — the scale RMSE/MAE are judged against. */
export function meanAbsActual(data: ForecastPoint[]): number | null {
  if (data.length === 0) return null
  return data.reduce((a, d) => a + Math.abs(d.actual), 0) / data.length
}

export interface MetricMeta {
  label: string
  sub: string
  icon: LucideIcon
  unit?: 'target' | '%'
  format: (v: number) => string
  /** Tone from the value's quality; `scale` is the mean |actual| for scale-dependent errors. */
  tone: (v: number, scale: number | null) => CardStatTone
}

const band = (v: number, good: number, fair: number): CardStatTone => (v <= good ? 'success' : v <= fair ? 'warning' : 'danger')
const relativeError = (v: number, scale: number | null): CardStatTone => (scale && scale > 0 ? band(v / scale, 0.1, 0.2) : 'blue')

export const FORECAST_METRICS: Record<string, MetricMeta> = {
  rmse: { label: 'RMSE', sub: 'Root mean squared error', icon: TrendingDown, unit: 'target', format: (v) => formatNumber(v, 2), tone: relativeError },
  mae: { label: 'MAE', sub: 'Mean absolute error', icon: Minus, unit: 'target', format: (v) => formatNumber(v, 2), tone: relativeError },
  r2: { label: 'R²', sub: 'Target above 0.8', icon: Target, format: (v) => formatNumber(v, 3), tone: (v) => (v >= 0.8 ? 'success' : v >= 0.6 ? 'warning' : 'danger') },
  mape: { label: 'MAPE', sub: 'Mean abs. % error', icon: Percent, unit: '%', format: (v) => formatNumber(v, 1), tone: (v) => band(v, 10, 20) },
  smape: { label: 'sMAPE', sub: 'Symmetric MAPE', icon: Percent, unit: '%', format: (v) => formatNumber(v, 1), tone: (v) => band(v, 10, 20) },
  pinball: { label: 'Pinball loss', sub: 'Quantile calibration · lower is better', icon: Rows3, unit: 'target', format: (v) => formatNumber(v, 4), tone: () => 'violet' },
  crps: { label: 'CRPS', sub: 'Continuous ranked prob. score', icon: Braces, unit: 'target', format: (v) => formatNumber(v, 4), tone: () => 'violet' },
}

export const METRIC_ORDER = ['rmse', 'mae', 'r2', 'mape', 'smape', 'pinball', 'crps']

const COLUMN_ORDER = ['timestamp', 't', 'day', 'hour', 'actual', 'forecasted', 'p10', 'p90', 'baseline', 'error', 'absoluteError']

/** Every column present in the rows, well-known ones first. */
export function forecastColumns(rows: ForecastDataRow[]): string[] {
  const found = new Set<string>()
  for (const row of rows) for (const key of Object.keys(row)) found.add(key)
  const known = COLUMN_ORDER.filter((c) => found.has(c))
  const rest = [...found].filter((c) => !COLUMN_ORDER.includes(c)).sort((a, b) => a.localeCompare(b))
  return [...known, ...rest]
}

export function formatCell(value: unknown): string {
  if (typeof value === 'number') return Number.isInteger(value) ? formatNumber(value) : formatNumber(value, 3)
  if (value == null || value === '') return '—'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

export function toCsv(rows: ForecastDataRow[], columns: string[]): string {
  const escape = (v: unknown) => {
    const s = v == null ? '' : String(v)
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
  }
  return [columns.join(','), ...rows.map((row) => columns.map((c) => escape(row[c])).join(','))].join('\n')
}

/** Rows between two samples in minutes, from the first two timestamps. */
export function resolutionMinutes(rows: ForecastDataRow[]): number | null {
  if (rows.length < 2) return null
  const step = (new Date(rows[1].timestamp).getTime() - new Date(rows[0].timestamp).getTime()) / 60_000
  return Number.isFinite(step) && step > 0 ? step : null
}

export function formatMinutes(minutes: number | null | undefined): string {
  if (minutes == null || !Number.isFinite(minutes) || minutes <= 0) return '—'
  return minutes % 60 === 0 ? `${minutes / 60} h` : `${minutes} min`
}

/** `forecastConfig` arrives camel- or snake-cased depending on the runner. */
export function readForecastConfig(results: ExperimentResults | null): Record<string, unknown> | null {
  if (!results) return null
  const raw = (results.forecastConfig ?? (results as unknown as { forecast_config?: Record<string, unknown> }).forecast_config) as
    | Record<string, unknown>
    | undefined
  if (!raw || Object.keys(raw).length === 0) return null
  const pick = (...keys: string[]) => keys.map((k) => raw[k]).find((v) => v != null && v !== '')
  return {
    modelName: pick('modelName', 'model_name'),
    modelVersion: pick('modelVersion', 'model_version'),
    artifactSha256: pick('artifactSha256', 'artifact_sha256'),
    updateTime: pick('updateTime', 'update_time'),
    resolutionMinutes: pick('resolutionMinutes', 'resolution_minutes'),
    forecastHorizonSteps: pick('forecastHorizonSteps', 'forecast_horizon_steps'),
    targetRole: pick('targetRole', 'target_role'),
    seriesRoles: pick('seriesRoles', 'series_roles'),
  }
}

export function evidenceText(value: unknown): string {
  if (Array.isArray(value)) return value.length > 0 ? value.join(', ') : '—'
  if (value == null || value === '') return '—'
  return String(value)
}

/** Algorithm that silently fell back to the seasonal-naive baseline, with its reason. */
export function findInferenceFallback(results: ExperimentResults | null): { algorithm: string; reason?: string } | null {
  const entry = Object.entries(results?.perAlgorithm ?? {}).find(
    ([, info]) => (info as { inferenceFallback?: boolean } | undefined)?.inferenceFallback === true,
  )
  if (!entry) return null
  return { algorithm: entry[0], reason: (entry[1] as { inferenceFallbackReason?: string }).inferenceFallbackReason }
}

/* ── Run lifecycle ────────────────────────────────────────────────────────── */

export const RUN_STAGES = [
  { id: 'queued', label: 'Queued', active: 'Waiting for a worker', description: 'In the job queue' },
  { id: 'preparing', label: 'Preparing data', active: 'Loading history & covariates', description: 'History, weather and features' },
  { id: 'training', label: 'Training', active: 'Fitting the forecast model', description: 'Model fit and inference' },
  { id: 'evaluating', label: 'Evaluating', active: 'Scoring against actuals', description: 'Metrics and backtest' },
  { id: 'done', label: 'Done', active: 'Results ready', description: 'Results saved' },
] as const

/** Index into `RUN_STAGES` the run has reached (for a failed run: the stage it failed in). */
export function runStageIndex(experiment: Pick<Experiment, 'status' | 'progressPct' | 'logs'>): number {
  if (experiment.status === 'completed') return 4
  if (experiment.status === 'queued') return 0
  const text = experiment.logs.join('\n').toLowerCase()
  const progress = experiment.progressPct ?? 0
  let stage = progress >= 75 ? 3 : progress >= 20 ? 2 : 1
  if (/evaluat|backtest|scoring|metrics/.test(text)) stage = Math.max(stage, 3)
  else if (/train|fitting|epoch|inference|forecasting workflow/.test(text)) stage = Math.max(stage, 2)
  return stage
}

/** A run's raw result payload for display: pretty JSON when parseable, the raw string otherwise; undefined when empty. */
export function formatRawOutput(raw: unknown): string | undefined {
  if (raw == null || raw === '') return undefined
  let text: string
  if (typeof raw !== 'string') text = JSON.stringify(raw, null, 2)
  else {
    try {
      text = JSON.stringify(JSON.parse(raw), null, 2)
    } catch {
      text = raw
    }
  }
  return text.trim().length > 2 ? text : undefined
}
