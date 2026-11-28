/**
 * Algorithm Ranking API Client
 * 
 * Phase 6: Multi-criteria algorithm ranking with configurable weights.
 */

import { apiFetch } from '@/lib/api/core'

/**
 * Algorithm metrics for ranking
 */
export interface AlgorithmMetrics {
  algorithm: string
  cost_eur?: number
  solve_time_s?: number
  violations?: number
  self_consumption_pct?: number
  self_sufficiency_pct?: number
}

/**
 * Request schema for algorithm ranking
 */
export interface RankingRequest {
  algorithm_results: AlgorithmMetrics[]
  cost_weight?: number
  speed_weight?: number
  reliability_weight?: number
  explainability_weight?: number
  custom_explainability?: Record<string, number>
}

/**
 * Score breakdown for a single algorithm
 */
export interface AlgorithmScore {
  algorithm: string
  rank: number
  total_score: number
  cost_score: number
  speed_score: number
  reliability_score: number
  explainability_score: number
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  raw_metrics: Record<string, any>
}

/**
 * Response schema for algorithm ranking
 */
export interface RankingResponse {
  scores: AlgorithmScore[]
  criteria: RankingCriteria
  algorithms_ranked: number
  best_algorithm: string
  scoring_explanation: Record<string, string>
}

/**
 * Ranking criteria weights
 */
export interface RankingCriteria {
  cost_weight: number
  speed_weight: number
  reliability_weight: number
  explainability_weight: number
}

/**
 * Run algorithm ranking based on weighted multi-criteria scoring
 * 
 * @param token - Auth token
 * @param request - Algorithm metrics with weights
 * @returns Ranked algorithms with scores
 */
export async function rankAlgorithms(
  token: string,
  request: RankingRequest,
): Promise<RankingResponse> {
  return apiFetch<RankingResponse>('/algorithm-ranking', {
    method: 'POST',
    token,
    body: JSON.stringify(request),
  })
}

/**
 * Get predefined ranking presets
 * 
 * @param token - Auth token
 * @returns Named presets with weight configurations
 */
export async function getRankingPresets(
  token: string,
): Promise<Record<string, RankingCriteria>> {
  return apiFetch<Record<string, RankingCriteria>>('/algorithm-ranking/presets', {
    method: 'GET',
    token,
  })
}

/**
 * Helper to convert AlgorithmResult[] to RankingRequest format
 */
export function toRankingRequest(
  algorithms: Array<{
    name: string
    cost_eur?: number
    solve_time_s?: number
    violations?: number
  }>,
  weights?: Partial<RankingCriteria>,
): RankingRequest {
  return {
    algorithm_results: algorithms.map((a) => ({
      algorithm: a.name,
      cost_eur: a.cost_eur,
      solve_time_s: a.solve_time_s,
      violations: a.violations ?? 0,
    })),
    cost_weight: weights?.cost_weight,
    speed_weight: weights?.speed_weight,
    reliability_weight: weights?.reliability_weight,
    explainability_weight: weights?.explainability_weight,
  }
}
