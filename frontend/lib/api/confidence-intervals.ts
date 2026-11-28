/**
 * Confidence Interval API Client
 *
 * Phase 5: Statistical analysis endpoints for SAC/PPO algorithms
 * with multi-seed execution. Provides mean ± std deviation and
 * 95% confidence intervals for key metrics.
 */

/**
 * Request schema for confidence interval computation
 */
export interface ConfidenceIntervalRequest {
  algorithm_name: string
  n_runs?: number
  seeds?: number[]
}

/**
 * Single metric with confidence interval bounds
 */
export interface ConfidenceMetric {
  mean: number
  std: number
  ci_lower: number
  ci_upper: number
  n_runs: number
}

/**
 * Hourly dispatch values with confidence bands
 */
export interface HourlyConfidenceBand {
  hour: number
  battery_charge_kw: ConfidenceMetric
  battery_discharge_kw: ConfidenceMetric
  grid_import_kw: ConfidenceMetric
  grid_export_kw: ConfidenceMetric
  battery_soc: ConfidenceMetric
}

/**
 * KPIs with confidence intervals
 */
export interface KPIsWithConfidence {
  total_cost_eur: ConfidenceMetric
  grid_import_kwh: ConfidenceMetric
  grid_export_kwh: ConfidenceMetric
  self_consumption_pct: ConfidenceMetric
  self_sufficiency_pct: ConfidenceMetric
  peak_import_kw: ConfidenceMetric
}

/**
 * Response schema for confidence interval computation
 */
export interface ConfidenceIntervalResponse {
  algorithm: string
  status: string
  mean_cost_eur: number
  cost_std_eur: number
  cost_ci_lower_eur: number
  cost_ci_upper_eur: number
  hourly_bands: HourlyConfidenceBand[]
  kpis_with_confidence: KPIsWithConfidence
  seeds: number[]
  n_runs: number
  metadata: {
    algorithm: string
    n_runs: number
    seeds: number[]
    mean_solve_time_s: number
    std_solve_time_s: number
    cost_variance_eur2: number
    cost_coefficient_of_variation: number
  }
}

/**
 * Compute confidence intervals for a stochastic algorithm.
 *
 * Runs the algorithm (SAC or PPO) multiple times with different
 * random seeds and computes mean, std, and 95% confidence intervals.
 *
 * @param simulationId - Simulation ID with problem inputs
 * @param request - Algorithm name and run configuration
 * @param token - Auth token
 * @returns Confidence interval results with hourly bands
 */
export async function computeConfidenceIntervals(
  simulationId: number,
  request: ConfidenceIntervalRequest,
  token: string,
): Promise<ConfidenceIntervalResponse> {
  const url = `/api/v1/simulations/${simulationId}/confidence-intervals`
  const res = await fetch(url, {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${token}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify(request),
  })

  if (!res.ok) {
    const text = await res.text().catch(() => '')
    throw new Error(text || `Failed to compute confidence intervals (${res.status})`)
  }

  return res.json()
}

/**
 * Get list of algorithms that support confidence intervals.
 *
 * @param token - Auth token
 * @returns List of stochastic algorithm names
 */
export async function getSupportedAlgorithms(
  token: string,
): Promise<string[]> {
  const url = `/api/v1/simulations/0/confidence-intervals/supported-algorithms`
  const res = await fetch(url, {
    headers: {
      Authorization: `Bearer ${token}`,
    },
  })

  if (!res.ok) {
    const text = await res.text().catch(() => '')
    throw new Error(text || `Failed to fetch supported algorithms (${res.status})`)
  }

  return res.json()
}

/**
 * Helper to extract CI upper/lower arrays from hourly bands
 * for use with the OverlaidTimeSeriesChart component.
 *
 * @param bands - Hourly confidence bands from API response
 * @param field - Which field to extract (e.g., 'grid_import_kw')
 * @returns Object with ci_upper and ci_lower arrays
 */
export function extractCiArrays(
  bands: HourlyConfidenceBand[],
  field: keyof Omit<HourlyConfidenceBand, 'hour'>,
): { ci_upper: number[]; ci_lower: number[] } {
  return {
    ci_upper: bands.map((b) => (b[field] as ConfidenceMetric).ci_upper),
    ci_lower: bands.map((b) => (b[field] as ConfidenceMetric).ci_lower),
  }
}

/**
 * Helper to compute a human-readable summary string.
 *
 * @param metric - A confidence metric
 * @param unit - Unit suffix (e.g., 'EUR', 'kWh')
 * @returns Formatted string like "120.50 ± 5.20 EUR [110.3, 130.7]"
 */
export function formatConfidenceMetric(
  metric: ConfidenceMetric,
  unit: string,
): string {
  return `${metric.mean.toFixed(2)} ± ${metric.std.toFixed(2)} ${unit} [${metric.ci_lower.toFixed(1)}, ${metric.ci_upper.toFixed(1)}]`
}
