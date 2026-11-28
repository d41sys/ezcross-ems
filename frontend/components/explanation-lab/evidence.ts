import { formatNumber } from '@/lib/formatters'
import type { ExplanationBlock } from '@/types/explanation-artifact'

/** Block ids the backend computes per workload (`services/explanations`). */
const FORECAST_BLOCKS = ['driver_ranking', 'residuals', 'uncertainty', 'feature_time_attribution', 'sensitivity']
const OPTIMISATION_BLOCKS = ['objective_decomposition', 'constraint_activity']

export function workloadBlocks(workload: string | undefined): string[] {
  return workload === 'optimisation' ? OPTIMISATION_BLOCKS : FORECAST_BLOCKS
}

/* ── Payload shapes (mirror backend `forecasting_evidence.py`) ─────────────── */

export interface ResidualPoint {
  /** Display label (`"D1 00:00"` on real runs, ISO in older fixtures). */
  t?: string
  /** ISO timestamp of the validation row — the only field calendar cohorts may rely on. */
  timestamp?: string | null
  hour?: number
  day?: number
  actual?: number | null
  forecasted?: number | null
  baseline?: number | null
  error?: number | null
}

interface BaselineComparison {
  rows: number
  model_mae: number
  baseline_mae: number
  model_rmse: number
  baseline_rmse: number
  mae_skill: number | null
}

export interface ResidualsPayload {
  series?: ResidualPoint[]
  summary?: { mae?: number; rmse?: number; mean_error?: number; max_abs_error?: number }
  by_hour?: Array<{ hour: number; mae: number; mean_error: number }>
  baseline?: BaselineComparison | null
}

export interface UncertaintyPoint {
  t?: string
  timestamp?: string | null
  p10?: number | null
  p50?: number | null
  p90?: number | null
  actual?: number | null
}

export interface UncertaintyPayload {
  series?: UncertaintyPoint[]
  summary?: { mean_interval_width?: number | null; coverage_p10_p90?: number | null }
}

export interface DriverPayload {
  features?: Array<{ feature: string; importance: number }>
  association_note?: string
}

export interface SensitivityFeature {
  feature: string
  slope: number
  std: number
  effect_per_std: number
  correlation: number
  n: number
}

export interface SensitivityPayload {
  features?: SensitivityFeature[]
  note?: string
}

export interface ObjectivePayload {
  components?: Record<string, number>
  total?: number
  recomputed_total?: number
  building_breakdown?: Record<string, { imports: number; exports: number }>
}

export interface ConstraintRow {
  name: string
  status: string
  slack: number
}

export function payloadOf<T>(block: ExplanationBlock | null | undefined): T | null {
  return (block?.inline_payload as T | null | undefined) ?? null
}

/* ── Formatting ─────────────────────────────────────────────────────────── */

/** `9,508 kWh` / `14.82 kW` / `0.91` — units come from the block, never assumed. */
export function formatQuantity(value: number | null | undefined, units: string | null | undefined): string {
  if (value == null || Number.isNaN(value)) return '—'
  const digits = Math.abs(value) >= 100 ? 0 : 2
  const text = formatNumber(value, digits)
  return units ? `${text} ${units}` : text
}

export function humanize(name: string): string {
  return name.replace(/_/g, ' ')
}

/* ── Calendar ───────────────────────────────────────────────────────────── */

const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})/

/**
 * Calendar fields of a validation row, read from the ISO date prefix so no timezone shift can move
 * an hour to the neighbouring day. `t` is used only when it is itself ISO (older artifacts label
 * rows `D1 00:00`, which carries no calendar date) → `null`.
 */
function pointCalendar(point: { t?: string; timestamp?: string | null }): { weekday: number; month: number } | null {
  const match = ISO_DATE.exec(point.timestamp ?? point.t ?? '')
  if (!match) return null
  const [, y, m, d] = match
  const date = new Date(Date.UTC(Number(y), Number(m) - 1, Number(d)))
  return { weekday: date.getUTCDay(), month: date.getUTCMonth() }
}

const TIME_OF_DAY = /T(\d{2}:\d{2})/

/** `Tue 26 Aug, 15:00` for ISO rows; the display label otherwise. */
export function formatPointTime(point: ResidualPoint): string {
  const cal = pointCalendar(point)
  const iso = point.timestamp ?? point.t ?? ''
  if (!cal) return point.t ?? (point.hour != null ? `Hour ${point.hour}` : '—')
  const [, y, m, d] = ISO_DATE.exec(iso)!
  const date = new Date(Date.UTC(Number(y), Number(m) - 1, Number(d)))
  const day = date.toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', timeZone: 'UTC' })
  const time = TIME_OF_DAY.exec(iso)?.[1]
  return time ? `${day}, ${time}` : day
}

/* ── Cohorts ────────────────────────────────────────────────────────────── */

type CohortId = 'weekday' | 'weekend' | 'summer' | 'winter' | 'high_error'

export interface CohortDefinition {
  id: CohortId
  label: string
  description: string
  /** Needs calendar timestamps on the validation rows. */
  calendar: boolean
}

export const COHORTS: CohortDefinition[] = [
  { id: 'weekday', label: 'Weekdays', description: 'Monday–Friday hours', calendar: true },
  { id: 'weekend', label: 'Weekends', description: 'Saturday–Sunday hours', calendar: true },
  { id: 'summer', label: 'Summer', description: 'June–August hours', calendar: true },
  { id: 'winter', label: 'Winter', description: 'December–February hours', calendar: true },
  { id: 'high_error', label: 'High error', description: 'Hours missing by more than 1.5× MAE', calendar: false },
]

export function cohortLabel(id: string | null | undefined): string | null {
  if (!id) return null
  return COHORTS.find(c => c.id === id)?.label ?? humanize(id)
}

/** Hours whose absolute error exceeds 1.5× the global MAE. */
export function highErrorThreshold(mae: number | null | undefined): number | null {
  return mae != null && mae > 0 ? 1.5 * mae : null
}

export function matchesCohort(point: ResidualPoint, cohort: string | null, threshold: number | null): boolean {
  if (!cohort) return true
  if (cohort === 'high_error') return threshold != null && point.error != null && Math.abs(point.error) > threshold
  const cal = pointCalendar(point)
  if (!cal) return false
  switch (cohort) {
    case 'weekday':
      return cal.weekday >= 1 && cal.weekday <= 5
    case 'weekend':
      return cal.weekday === 0 || cal.weekday === 6
    case 'summer':
      return cal.month >= 5 && cal.month <= 7
    case 'winter':
      return cal.month === 11 || cal.month <= 1
    default:
      return false
  }
}

export interface CohortAvailability extends CohortDefinition {
  count: number
  /** Why the cohort cannot be selected; `null` when it can. */
  unavailable: string | null
}

/** Real per-cohort hour counts, with an honest reason for every cohort that has no hours. */
export function cohortAvailability(series: ResidualPoint[], mae: number | null | undefined): CohortAvailability[] {
  const threshold = highErrorThreshold(mae)
  const hasCalendar = series.some(p => pointCalendar(p) != null)
  return COHORTS.map(def => {
    const count = series.filter(p => matchesCohort(p, def.id, threshold)).length
    let unavailable: string | null = null
    if (series.length === 0) unavailable = 'No validation residuals computed'
    else if (def.calendar && !hasCalendar) unavailable = 'Rows have no calendar dates — Recompute to add them'
    else if (count === 0)
      unavailable = def.id === 'high_error' ? 'No hour misses by more than 1.5× MAE' : `No validation hours fall in ${def.description.replace(' hours', '')}`
    return { ...def, count, unavailable }
  })
}

/** Error statistics over a subset of residual points. */
export function errorStats(points: ResidualPoint[]): { mae: number | null; rmse: number | null; bias: number | null; n: number } {
  const errors = points.map(p => p.error).filter((e): e is number => e != null)
  if (errors.length === 0) return { mae: null, rmse: null, bias: null, n: 0 }
  const n = errors.length
  return {
    mae: errors.reduce((s, e) => s + Math.abs(e), 0) / n,
    rmse: Math.sqrt(errors.reduce((s, e) => s + e * e, 0) / n),
    bias: errors.reduce((s, e) => s + e, 0) / n,
    n,
  }
}

/** Share of points whose actual lies inside [p10, p90]; `null` without bounded points. */
export function bandCoverage(points: UncertaintyPoint[]): number | null {
  const bounded = points.filter(u => u.actual != null && u.p10 != null && u.p90 != null)
  if (bounded.length === 0) return null
  return bounded.filter(u => u.actual! >= u.p10! && u.actual! <= u.p90!).length / bounded.length
}
