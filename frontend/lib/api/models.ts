import { apiFetch } from '@/lib/api/core'

export interface ForecastModel {
  modelId: string
  modelName: string
  modelVersion: number
  algorithmId: string
  targetRole: string
  resolutionMinutes: number
  horizonSteps: number
  createdAt: string
  artifactSha256: string
  featureColumns: string[]
  compatibleEngineVersion: string | null
}

interface ForecastModelApiResponse {
  model_id: string
  model_name: string
  model_version: number
  algorithm_id: string
  target_role: string
  resolution_minutes: number
  horizon_steps: number
  created_at: string
  artifact_sha256: string
  feature_columns: string[]
  compatible_engine_version: string | null
}

function mapToModel(row: ForecastModelApiResponse): ForecastModel {
  return {
    modelId: row.model_id,
    modelName: row.model_name,
    modelVersion: row.model_version,
    algorithmId: row.algorithm_id,
    targetRole: row.target_role,
    resolutionMinutes: row.resolution_minutes,
    horizonSteps: row.horizon_steps,
    createdAt: row.created_at,
    artifactSha256: row.artifact_sha256,
    featureColumns: row.feature_columns,
    compatibleEngineVersion: row.compatible_engine_version,
  }
}

export interface ForecastModelFilters {
  algorithmId?: string
  targetRole?: string
  resolutionMinutes?: number
}

export async function getForecastModels(
  token: string,
  filters: ForecastModelFilters = {},
): Promise<ForecastModel[]> {
  const params = new URLSearchParams()
  if (filters.algorithmId) params.set('algorithm_id', filters.algorithmId)
  if (filters.targetRole) params.set('target_role', filters.targetRole)
  if (filters.resolutionMinutes != null) {
    params.set('resolution_minutes', String(filters.resolutionMinutes))
  }
  const query = params.toString()
  const rows = await apiFetch<ForecastModelApiResponse[]>(
    `/api/v1/models${query ? `?${query}` : ''}`,
    { token },
  )
  return rows.map(mapToModel)
}

// Model comparison types
export interface ModelMetrics {
  id: string
  name: string
  smape: number | null
  mae: number | null
  rmse: number | null
  r2: number | null
  status: "trained" | "available" | "placeholder"
}

export interface ModelComparisonResponse {
  models: ModelMetrics[]
  best_model: string | null
  dataset: string
  comparison_time_ms: number
}

/**
 * Get model comparison metrics for all available forecasting models.
 */
export async function getModelComparison(
  options: { token?: string } = {},
): Promise<ModelComparisonResponse> {
  const response = await apiFetch<ModelComparisonResponse>(
    "/api/v1/experiments/models/comparison",
    { token: options.token }
  )
  return response
}

export interface AccuracyTimeSeriesPoint {
  date: string
  smape: number | null
  mae: number | null
  count: number
}

export async function getAccuracyTimeSeries(
  experimentId: number,
  options: { days?: number; modelId?: string; token?: string } = {},
): Promise<AccuracyTimeSeriesPoint[]> {
  const params = new URLSearchParams()
  if (options.days !== undefined) params.set('days', String(options.days))
  if (options.modelId) params.set('model_id', options.modelId)
  const query = params.toString()
  return apiFetch<AccuracyTimeSeriesPoint[]>(
    `/api/v1/experiments/${experimentId}/accuracy${query ? `?${query}` : ''}`,
    { token: options.token },
  )
}
