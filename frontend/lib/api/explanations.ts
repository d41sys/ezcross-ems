/**
 * API client for SHAP explanations and XAI features.
 * Phase 1: SHAP + counterfactuals.
 */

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
  if (options?.hours) {
    params.set('hours', options.hours.join(','))
  }

  const url = `/api/v1/simulations/${simulationId}/explanations${params.toString() ? `?${params}` : ''}`
  const res = await fetch(url, {
    headers: {
      Authorization: `Bearer ${token}`,
      'Content-Type': 'application/json',
    },
  })

  if (!res.ok) {
    const text = await res.text().catch(() => '')
    throw new Error(text || `Failed to fetch SHAP explanation (${res.status})`)
  }

  return res.json()
}

/**
 * Fetch SHAP summary (aggregated across all hours).
 */
export async function getShapSummary(
  simulationId: number,
  token: string
): Promise<ShapSummaryResponse> {
  const url = `/api/v1/simulations/${simulationId}/explanations/summary`
  const res = await fetch(url, {
    headers: {
      Authorization: `Bearer ${token}`,
      'Content-Type': 'application/json',
    },
  })

  if (!res.ok) {
    const text = await res.text().catch(() => '')
    throw new Error(text || `Failed to fetch SHAP summary (${res.status})`)
  }

  return res.json()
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
  const url = `/api/v1/simulations/${simulationId}/counterfactuals`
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
    throw new Error(text || `Failed to generate counterfactual (${res.status})`)
  }

  return res.json()
}

/**
 * List all counterfactuals for a simulation.
 */
export async function listCounterfactuals(
  simulationId: number,
  token: string
): Promise<CounterfactualResponse[]> {
  const url = `/api/v1/simulations/${simulationId}/counterfactuals`
  const res = await fetch(url, {
    headers: {
      Authorization: `Bearer ${token}`,
      'Content-Type': 'application/json',
    },
  })

  if (!res.ok) {
    const text = await res.text().catch(() => '')
    throw new Error(text || `Failed to list counterfactuals (${res.status})`)
  }

  return res.json()
}
