/**
 * API client for SHAP explanations and XAI features.
 * Phase 1: SHAP + counterfactuals + hourly natural-language explanations.
 */

import { apiFetch } from '@/lib/api/core'

export interface HourlyExplanationData {
  hour: number
  explanation: string
  template_used: string
  confidence: number
  level: string
  state_snapshot: {
    price: number
    soc: number | null
    action: string
    grid_import: number
    grid_export: number
  }
}

export async function getSimulationHourExplanation(
  simulationId: number,
  hour: number,
  level: 'simple' | 'detailed' = 'simple',
  token?: string,
): Promise<HourlyExplanationData> {
  return apiFetch<HourlyExplanationData>(
    `/simulations/${simulationId}/explain/${hour}?level=${encodeURIComponent(level)}`,
    { token },
  )
}

export interface ShapExplanation {
  id: number
  simulation_id: number
  algorithm: string
  state_hash: string
  feature_importance: Record<string, number>
  top_features: string[]
  computation_time_s: number | null
  shap_method: string
  created_at: string
  expires_at: string | null
}

export interface FeatureImportanceSummary {
  feature_name: string
  mean_importance: number
  std_importance: number
  rank: number
}

export interface ShapSummaryResponse {
  simulation_id: number
  algorithm: string
  feature_summary: FeatureImportanceSummary[]
  num_hours_explained: number
  total_computation_time_s: number | null
  created_at: string
}

/**
 * Fetch SHAP explanation for a simulation.
 */
export async function getShapExplanation(
  simulationId: number,
  token: string,
  options?: {
    force_recompute?: boolean
    hours?: number[]
  }
): Promise<ShapExplanation> {
  const params = new URLSearchParams()
  if (options?.force_recompute) {
    params.set('force_recompute', 'true')
  }
  if (options?.hours && options.hours.length > 0) {
    params.set('hours', options.hours.join(','))
  }

  const query = params.toString()
  return apiFetch<ShapExplanation>(
    `/simulations/${simulationId}/explanations${query ? `?${query}` : ''}`,
    { token },
  )
}

/**
 * Fetch SHAP summary (aggregated across all hours).
 */
export async function getShapSummary(
  simulationId: number,
  token: string
): Promise<ShapSummaryResponse> {
  return apiFetch<ShapSummaryResponse>(
    `/simulations/${simulationId}/explanations/summary`,
    { token },
  )
}

/**
 * Counterfactual "what-if" analysis types (Phase 2).
 */
export interface CounterfactualRequest {
  parameter: string
  value: number
  ev_load_profile?: number[]
}

export interface CounterfactualResponse {
  id: number
  simulation_id: number
  original_params: Record<string, number>
  counterfactual_params: Record<string, number>
  original_cost: number
  counterfactual_cost: number
  cost_delta: number
  cost_delta_pct: number
  kpi_deltas: {
    grid_import_kwh: number
    grid_export_kwh: number
    self_sufficiency_pct: number
  } | null
  created_at: string
}

/**
 * Generate counterfactual "what-if" analysis.
 */
export async function generateCounterfactual(
  simulationId: number,
  request: CounterfactualRequest,
  token: string
): Promise<CounterfactualResponse> {
  return apiFetch<CounterfactualResponse>(
    `/simulations/${simulationId}/counterfactuals`,
    {
      method: 'POST',
      token,
      body: JSON.stringify(request),
    },
  )
}

/**
 * List all counterfactuals for a simulation.
 */
export async function listCounterfactuals(
  simulationId: number,
  token: string
): Promise<CounterfactualResponse[]> {
  return apiFetch<CounterfactualResponse[]>(
    `/simulations/${simulationId}/counterfactuals`,
    { token },
  )
}
