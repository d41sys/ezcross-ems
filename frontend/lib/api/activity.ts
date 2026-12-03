import { apiFetch } from '@/lib/api/core'

export type ActivityCategory = 'environment' | 'simulation' | 'forecast' | 'optimisation' | 'schedule' | 'dataset'
export type ActivityAction = 'created' | 'updated' | 'ran' | 'uploaded'
export type ActivityObjectType = 'environment' | 'environment_run' | 'simulation' | 'experiment' | 'forecast_task' | 'schedule' | 'dataset'

/** One change in the user's portfolio (GET /activity), newest first. */
export interface ActivityItem {
  id: string
  category: ActivityCategory
  action: ActivityAction
  objectType: ActivityObjectType
  objectId: number
  objectName: string
  status: string | null
  /** Engine, algorithm family, forecast type or dataset category. */
  detail: string | null
  environmentId: number | null
  environmentName: string | null
  forecastTaskId: number | null
  /** Schedule that launched a run, or the schedule itself. */
  scheduleId: number | null
  actorName: string | null
  occurredAt: string
}

export interface ActivityPage {
  items: ActivityItem[]
  total: number
  hasMore: boolean
}

export interface ActivityQuery {
  categories?: ActivityCategory[]
  environmentIds?: number[]
  search?: string
  inventory?: boolean
  skip?: number
  limit?: number
}

interface ActivityApiItem {
  id: string
  category: ActivityCategory
  action: ActivityAction
  object_type: ActivityObjectType
  object_id: number
  object_name: string
  status: string | null
  detail: string | null
  environment_id: number | null
  environment_name: string | null
  forecast_task_id: number | null
  schedule_id: number | null
  actor_name: string | null
  occurred_at: string
}

interface ActivityApiPage {
  items: ActivityApiItem[]
  total: number
  has_more: boolean
}

export async function getActivity(token: string, query: ActivityQuery = {}, signal?: AbortSignal): Promise<ActivityPage> {
  const qs = new URLSearchParams()
  query.categories?.forEach((category) => qs.append('category', category))
  query.environmentIds?.forEach((id) => qs.append('environment_id', String(id)))
  if (query.search?.trim()) qs.set('q', query.search.trim())
  if (query.inventory) qs.set('inventory', 'true')
  if (query.skip) qs.set('skip', String(query.skip))
  if (query.limit) qs.set('limit', String(query.limit))
  const suffix = qs.toString() ? `?${qs.toString()}` : ''

  const page = await apiFetch<ActivityApiPage>(`/activity${suffix}`, { token, cache: 'no-store', signal })
  return {
    total: page.total,
    hasMore: page.has_more,
    items: page.items.map((row) => ({
      id: row.id,
      category: row.category,
      action: row.action,
      objectType: row.object_type,
      objectId: row.object_id,
      objectName: row.object_name,
      status: row.status,
      detail: row.detail,
      environmentId: row.environment_id,
      environmentName: row.environment_name,
      forecastTaskId: row.forecast_task_id,
      scheduleId: row.schedule_id,
      actorName: row.actor_name,
      occurredAt: row.occurred_at,
    })),
  }
}
