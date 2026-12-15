import { apiFetch } from '@/lib/api/core'

export type ChampionMetric = 'smape' | 'mae' | 'rmse' | 'pinball' | 'crps' | 'r2'

export type PromotionTrigger =
  | 'auto_evaluate'
  | 'manual_promote'
  | 'rollback'
  | 'scheduled_retrain'

export type LeaderboardRole = 'champion' | 'challenger'

export interface ChampionPolicy {
  id: number
  forecast_task_id: number
  primary_metric: ChampionMetric
  min_improvement_pct: number
  auto_promote_enabled: boolean
  retrain_cron: string | null
  champion_experiment_id: number | null
  champion_algorithm: string | null
  champion_metric_value: number | null
  last_evaluated_at: string | null
  created_at: string
  updated_at: string
}

export interface ChampionPolicyUpdatePayload {
  primary_metric?: ChampionMetric
  min_improvement_pct?: number
  auto_promote_enabled?: boolean
  retrain_cron?: string | null
}

export interface CandidateMetrics {
  smape: number | null
  mae: number | null
  rmse: number | null
  r2: number | null
  pinball: number | null
  crps: number | null
}

export interface LeaderboardEntry {
  rank: number
  experiment_id: number
  experiment_name: string | null
  algorithm: string
  primary_metric: ChampionMetric
  primary_metric_value: number
  metrics: CandidateMetrics
  delta_vs_champion: number | null
  improvement_pct_vs_champion: number | null
  beats_threshold: boolean
  role: LeaderboardRole
  completed_at: string | null
}

export interface PromotionEvent {
  id: number
  forecast_task_id: number
  trigger: PromotionTrigger
  previous_algorithm: string | null
  previous_experiment_id: number | null
  previous_metric_value: number | null
  new_algorithm: string
  new_experiment_id: number | null
  new_metric_value: number
  metric_name: ChampionMetric
  improvement_pct: number | null
  reason: string
  created_at: string
}

export interface TaskLeaderboardResponse {
  forecast_task_id: number
  forecast_task_name: string
  forecast_type: string
  higher_is_better: boolean
  policy: ChampionPolicy
  leaderboard: LeaderboardEntry[]
  promotion_history: PromotionEvent[]
}

export interface EvaluateChallengersResponse {
  promoted: boolean
  reason: string
  promotion_event: PromotionEvent | null
  leaderboard: TaskLeaderboardResponse
}

export interface ManualPromotePayload {
  experiment_id: number
  algorithm: string
  reason?: string
  trigger?: 'manual_promote' | 'rollback'
}

export async function getTaskLeaderboard(
  taskId: number,
  token?: string,
): Promise<TaskLeaderboardResponse> {
  return apiFetch<TaskLeaderboardResponse>(`/forecasting/tasks/${taskId}/leaderboard`, {
    token,
  })
}

export async function updateChampionPolicy(
  taskId: number,
  payload: ChampionPolicyUpdatePayload,
  token?: string,
): Promise<ChampionPolicy> {
  return apiFetch<ChampionPolicy>(`/forecasting/tasks/${taskId}/champion-policy`, {
    method: 'PUT',
    body: JSON.stringify(payload),
    token,
  })
}

export async function evaluateChallengers(
  taskId: number,
  token?: string,
): Promise<EvaluateChallengersResponse> {
  return apiFetch<EvaluateChallengersResponse>(
    `/forecasting/tasks/${taskId}/evaluate-challengers`,
    {
      method: 'POST',
      token,
    },
  )
}

export async function promoteCandidate(
  taskId: number,
  payload: ManualPromotePayload,
  token?: string,
): Promise<EvaluateChallengersResponse> {
  return apiFetch<EvaluateChallengersResponse>(`/forecasting/tasks/${taskId}/promote`, {
    method: 'POST',
    body: JSON.stringify(payload),
    token,
  })
}
