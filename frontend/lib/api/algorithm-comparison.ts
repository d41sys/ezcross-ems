/**
 * Algorithm Comparison API Client
 * 
 * Phase 3: Multi-algorithm comparison with parallel execution.
 * Complements the existing building-level comparison API in comparisons.ts
 */

import { apiFetch } from '@/lib/api/core'

/**
 * Request schema for algorithm comparison
 */
export interface AlgorithmComparisonRequest {
  algorithms: string[]
  timeout_seconds?: number
}

/**
 * Summary of a single algorithm's results
 */
export interface AlgorithmResult {
  name: string
  status: 'optimal' | 'feasible' | 'infeasible' | 'error' | 'fallback'
  solve_time_s: number | null
  cost_eur: number | null
  grid_import_kwh: number | null
  grid_export_kwh: number | null
  self_consumption_pct: number | null
  self_sufficiency_pct: number | null
  peak_import_kw: number | null
  violations: number | null
  rank: number | null
  error: string | null
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  metadata: Record<string, any>
}

/**
 * Problem summary
 */
export interface ProblemSummary {
  horizon_hours: number
  num_assets: number
  grid_limit_kw: number
}

/**
 * Response schema for algorithm comparison
 */
export interface AlgorithmComparisonResponse {
  simulation_id: number
  algorithms: AlgorithmResult[]
  problem_summary: ProblemSummary
}

/**
 * Run algorithm comparison on a completed simulation
 * 
 * @param token - Auth token
 * @param simulationId - Simulation ID (must be completed)
 * @param request - Algorithm comparison request
 * @returns Comparison results ranked by cost
 */
export async function compareAlgorithms(
  token: string,
  simulationId: number,
  request: AlgorithmComparisonRequest,
): Promise<AlgorithmComparisonResponse> {
  return apiFetch<AlgorithmComparisonResponse>(
    `/simulations/${simulationId}/compare`,
    {
      method: 'POST',
      token,
      body: JSON.stringify(request),
    }
  )
}

/**
 * Get cached comparison results (if available)
 * 
 * Note: Currently returns 404 as comparisons are computed on-demand.
 * This is a placeholder for future caching support.
 * 
 * @param token - Auth token
 * @param simulationId - Simulation ID
 * @returns Cached comparison results or 404
 */
export async function getAlgorithmComparison(
  token: string,
  simulationId: number,
): Promise<AlgorithmComparisonResponse> {
  return apiFetch<AlgorithmComparisonResponse>(
    `/simulations/${simulationId}/compare`,
    {
      method: 'GET',
      token,
      cache: 'no-store',
    }
  )
}

export interface AlgorithmRecommendation {
  algorithm: string
  confidence: number
  rationale: string
  simulation_id?: number
}

export async function getAlgorithmRecommendation(
  simulationId: number,
  optimizationGoal = 'balanced',
  token?: string,
): Promise<AlgorithmRecommendation> {
  return apiFetch<AlgorithmRecommendation>(
    `/simulations/${simulationId}/recommendation?optimization_goal=${encodeURIComponent(optimizationGoal)}`,
    { token },
  )
}
