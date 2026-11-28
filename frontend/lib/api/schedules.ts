import { apiFetch } from '@/lib/api/core'

export interface ScheduleRun {
  id: number
  status: string
  createdAt: string
  durationSec: number | null
  metrics: Record<string, number | null> | null
  errorMessage: string | null
}

export interface Schedule {
  id: number
  ownerId: number
  name: string
  templateConfig: Record<string, unknown>
  cronExpression: string | null
  intervalSeconds: number | null
  enabled: boolean
  nextRunAt: string | null
  lastRunExperimentId: number | null
  createdAt: string
  recentRuns: ScheduleRun[]
}

interface ScheduleApiResponse {
  id: number
  owner_id: number
  name: string
  template_config: Record<string, unknown>
  cron_expression: string | null
  interval_seconds: number | null
  enabled: boolean
  next_run_at: string | null
  last_run_experiment_id: number | null
  created_at: string
  recent_runs?: ScheduleApiRun[]
}

interface ScheduleApiRun {
  id: number
  status: string
  created_at: string
  duration_sec: number | null
  metrics: Record<string, number | null> | null
  error_message: string | null
}

function mapToRun(row: ScheduleApiRun): ScheduleRun {
  return {
    id: row.id,
    status: row.status,
    createdAt: row.created_at,
    durationSec: row.duration_sec,
    metrics: row.metrics,
    errorMessage: row.error_message,
  }
}

function mapToSchedule(row: ScheduleApiResponse): Schedule {
  return {
    id: row.id,
    ownerId: row.owner_id,
    name: row.name,
    templateConfig: row.template_config,
    cronExpression: row.cron_expression,
    intervalSeconds: row.interval_seconds,
    enabled: row.enabled,
    nextRunAt: row.next_run_at,
    lastRunExperimentId: row.last_run_experiment_id,
    createdAt: row.created_at,
    recentRuns: (row.recent_runs ?? []).map(mapToRun),
  }
}

export async function getSchedules(token: string): Promise<Schedule[]> {
  const rows = await apiFetch<ScheduleApiResponse[]>('/api/v1/schedules', { token })
  return rows.map(mapToSchedule)
}

export async function createSchedule(
  payload: {
    name: string
    templateConfig: Record<string, unknown>
    intervalSeconds?: number | null
    cronExpression?: string | null
    startInSeconds?: number
  },
  token: string,
): Promise<Schedule> {
  const row = await apiFetch<ScheduleApiResponse>('/api/v1/schedules', {
    method: 'POST',
    token,
    body: JSON.stringify({
      name: payload.name,
      template_config: payload.templateConfig,
      interval_seconds: payload.intervalSeconds ?? null,
      cron_expression: payload.cronExpression ?? null,
      start_in_seconds: payload.startInSeconds ?? 0,
    }),
  })
  return mapToSchedule(row)
}

export async function updateSchedule(
  id: number,
  patch: { enabled?: boolean; name?: string; intervalSeconds?: number },
  token: string,
): Promise<Schedule> {
  const row = await apiFetch<ScheduleApiResponse>(`/api/v1/schedules/${id}`, {
    method: 'PATCH',
    token,
    body: JSON.stringify({
      ...(patch.enabled !== undefined ? { enabled: patch.enabled } : {}),
      ...(patch.name !== undefined ? { name: patch.name } : {}),
      ...(patch.intervalSeconds !== undefined ? { interval_seconds: patch.intervalSeconds } : {}),
    }),
  })
  return mapToSchedule(row)
}

export async function deleteSchedule(id: number, token: string): Promise<void> {
  await apiFetch<void>(`/api/v1/schedules/${id}`, { method: 'DELETE', token })
}
