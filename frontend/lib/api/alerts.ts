import { apiFetch } from '@/lib/api/core'
import type { Notification } from '@/lib/api/notifications'

export type AlertRuleType =
  | 'forecast_degradation'
  | 'forecast_drift'
  | 'grid_limit_breach'
  | 'run_failed'
  | 'data_quality_low'

export type AlertOperator = 'gt' | 'gte' | 'lt' | 'lte'

export interface AlertRule {
  id: number
  user_id: number
  workspace_id: number | null
  environment_id: number | null
  name: string
  rule_type: AlertRuleType
  metric: string
  operator: AlertOperator
  threshold: number
  cooldown_minutes: number
  is_enabled: boolean
  last_triggered_at: string | null
  created_at: string
  updated_at: string
}

export interface AlertRuleCreateInput {
  name: string
  rule_type: AlertRuleType
  metric: string
  operator: AlertOperator
  threshold: number
  cooldown_minutes?: number
  is_enabled?: boolean
  workspace_id?: number | null
  environment_id?: number | null
}

export interface AlertRuleUpdateInput {
  name?: string
  rule_type?: AlertRuleType
  metric?: string
  operator?: AlertOperator
  threshold?: number
  cooldown_minutes?: number
  is_enabled?: boolean
  workspace_id?: number | null
  environment_id?: number | null
}

export interface AlertRuleListOptions {
  workspaceId?: number
  environmentId?: number
  ruleType?: AlertRuleType
}

export interface AlertEvaluateInput {
  rule_type: AlertRuleType
  metric: string
  value: number
  title?: string
  body?: string
  workspace_id?: number | null
  environment_id?: number | null
  metadata?: Record<string, unknown>
  auto_notify_if_no_rule?: boolean
}

export interface AlertEvaluateResult {
  triggered_rule_ids: number[]
  skipped_cooldown_rule_ids: number[]
  notifications_created: number
  notification_ids: number[]
}

export interface AlertSummary {
  total_rules: number
  enabled_rules: number
  unread_alerts_count: number
  recent_triggered: Notification[]
}

function encodePositiveIntId(value: number, name: string): string {
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value <= 0) {
    throw new RangeError(`${name} must be a positive integer`)
  }
  return encodeURIComponent(String(value))
}

export function getAlertRules(
  token: string,
  options: AlertRuleListOptions = {},
): Promise<AlertRule[]> {
  const params = new URLSearchParams()
  if (options.workspaceId !== undefined) {
    params.set('workspace_id', encodePositiveIntId(options.workspaceId, 'workspaceId'))
  }
  if (options.environmentId !== undefined) {
    params.set('environment_id', encodePositiveIntId(options.environmentId, 'environmentId'))
  }
  if (options.ruleType) {
    params.set('rule_type', options.ruleType)
  }
  const query = params.toString()
  const path = query ? `/alerts/rules?${query}` : '/alerts/rules'
  return apiFetch<AlertRule[]>(path, {
    token,
    cache: 'no-store',
  })
}

export function createAlertRule(
  payload: AlertRuleCreateInput,
  token: string,
): Promise<AlertRule> {
  return apiFetch<AlertRule>('/alerts/rules', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function updateAlertRule(
  ruleId: number,
  payload: AlertRuleUpdateInput,
  token: string,
): Promise<AlertRule> {
  const encodedId = encodePositiveIntId(ruleId, 'ruleId')
  return apiFetch<AlertRule>(`/alerts/rules/${encodedId}`, {
    method: 'PATCH',
    token,
    body: JSON.stringify(payload),
  })
}

export async function deleteAlertRule(ruleId: number, token: string): Promise<void> {
  const encodedId = encodePositiveIntId(ruleId, 'ruleId')
  await apiFetch<null>(`/alerts/rules/${encodedId}`, {
    method: 'DELETE',
    token,
  })
}

export function evaluateAlerts(
  payload: AlertEvaluateInput,
  token: string,
): Promise<AlertEvaluateResult> {
  return apiFetch<AlertEvaluateResult>('/alerts/evaluate', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  })
}

export function getAlertSummary(token: string): Promise<AlertSummary> {
  return apiFetch<AlertSummary>('/alerts/summary', {
    token,
    cache: 'no-store',
  })
}
