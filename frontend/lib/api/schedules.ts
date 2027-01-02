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
  /** IANA zone that a cron expression and an interval of whole days are read in. */
  timezone: string
  enabled: boolean
  nextRunAt: string | null
  lastRunExperimentId: number | null
  createdAt: string
  recentRuns: ScheduleRun[]
}

export function isUnderWay(run: ScheduleRun): boolean {
  return run.status === 'queued' || run.status === 'running'
}

interface ScheduleApiResponse {
  id: number
  owner_id: number
  name: string
  template_config: Record<string, unknown>
  cron_expression: string | null
  interval_seconds: number | null
  timezone: string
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

function encodePositiveIntId(value: number, name: string): string {
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value <= 0) {
    throw new RangeError(`${name} must be a positive integer`)
  }
  return encodeURIComponent(String(value))
}

function assertPositiveFiniteNumber(value: number, name: string): number {
  if (typeof value !== 'number' || !Number.isFinite(value) || value <= 0) {
    throw new RangeError(`${name} must be a finite positive number`)
  }
  return value
}

function assertNonNegativeFiniteNumber(value: number, name: string): number {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) {
    throw new RangeError(`${name} must be a finite non-negative number`)
  }
  return value
}

function assertNonEmptyName(value: string): string {
  if (typeof value !== 'string' || value.trim().length === 0) {
    throw new RangeError('Schedule name must be a non-empty string')
  }
  return value.trim()
}

function mapToSchedule(row: ScheduleApiResponse): Schedule {
  return {
    id: row.id,
    ownerId: row.owner_id,
    name: row.name,
    templateConfig: row.template_config,
    cronExpression: row.cron_expression,
    intervalSeconds: row.interval_seconds,
    timezone: row.timezone,
    enabled: row.enabled,
    nextRunAt: row.next_run_at,
    lastRunExperimentId: row.last_run_experiment_id,
    createdAt: row.created_at,
    recentRuns: Array.isArray(row.recent_runs) ? row.recent_runs.map(mapToRun) : [],
  }
}

export async function getSchedules(token: string): Promise<Schedule[]> {
  const rows = await apiFetch<ScheduleApiResponse[]>('/api/v1/schedules', { token })
  return Array.isArray(rows) ? rows.map(mapToSchedule) : []
}

export async function createSchedule(
  payload: {
    name: string
    templateConfig: Record<string, unknown>
    intervalSeconds?: number | null
    cronExpression?: string | null
    timezone?: string
    startInSeconds?: number
  },
  token: string,
): Promise<Schedule> {
  const name = assertNonEmptyName(payload.name)
  const intervalSeconds =
    payload.intervalSeconds != null
      ? assertPositiveFiniteNumber(payload.intervalSeconds, 'intervalSeconds')
      : null
  const startInSeconds =
    payload.startInSeconds !== undefined
      ? assertNonNegativeFiniteNumber(payload.startInSeconds, 'startInSeconds')
      : 0
  const cronExpression =
    typeof payload.cronExpression === 'string'
      ? payload.cronExpression.trim() || null
      : null

  const row = await apiFetch<ScheduleApiResponse>('/api/v1/schedules', {
    method: 'POST',
    token,
    body: JSON.stringify({
      name,
      template_config: payload.templateConfig,
      interval_seconds: intervalSeconds,
      cron_expression: cronExpression,
      timezone: payload.timezone,
      start_in_seconds: startInSeconds,
    }),
  })
  return mapToSchedule(row)
}

export async function updateSchedule(
  id: number,
  patch: { enabled?: boolean; name?: string; intervalSeconds?: number },
  token: string,
): Promise<Schedule> {
  const encodedId = encodePositiveIntId(id, 'scheduleId')
  const name = patch.name !== undefined ? assertNonEmptyName(patch.name) : undefined
  const intervalSeconds =
    patch.intervalSeconds !== undefined
      ? assertPositiveFiniteNumber(patch.intervalSeconds, 'intervalSeconds')
      : undefined

  const row = await apiFetch<ScheduleApiResponse>(`/api/v1/schedules/${encodedId}`, {
    method: 'PATCH',
    token,
    body: JSON.stringify({
      ...(patch.enabled !== undefined ? { enabled: patch.enabled } : {}),
      ...(name !== undefined ? { name } : {}),
      ...(intervalSeconds !== undefined ? { interval_seconds: intervalSeconds } : {}),
    }),
  })
  return mapToSchedule(row)
}

/** Makes one run now. Refused with 409 while a run of the schedule is under way. */
export async function runScheduleNow(id: number, token: string): Promise<void> {
  const encodedId = encodePositiveIntId(id, 'scheduleId')
  await apiFetch<unknown>(`/api/v1/schedules/${encodedId}/trigger`, { method: 'POST', token })
}

export async function deleteSchedule(id: number, token: string): Promise<void> {
  const encodedId = encodePositiveIntId(id, 'scheduleId')
  await apiFetch<void>(`/api/v1/schedules/${encodedId}`, { method: 'DELETE', token })
}
