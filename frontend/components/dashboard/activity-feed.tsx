import { Building2, CalendarClock, Cpu, Database, TrendingUp, Zap, type LucideIcon } from '@/components/ui/solar-icons'

import { Badge, Link, Text, Timeline, type TimelineItem, type TimelineItemState } from '@/components/ui'
import { RESOURCE_HREF } from '@/components/layout/resource-tabs'
import type { ActivityCategory, ActivityItem } from '@/lib/api/activity'
import { formatDateTime, formatRelativeTime, formatTime } from '@/lib/formatters'

/** Filter facets, in the order the activity toolbar lists them. */
export const ACTIVITY_CATEGORIES: { value: ActivityCategory; label: string; icon: LucideIcon }[] = [
  { value: 'environment', label: 'Environments', icon: Building2 },
  { value: 'simulation', label: 'Experiments', icon: Cpu },
  { value: 'forecast', label: 'Forecasts', icon: TrendingUp },
  { value: 'optimisation', label: 'Optimisations', icon: Zap },
  { value: 'schedule', label: 'Schedules', icon: CalendarClock },
  { value: 'dataset', label: 'Datasets', icon: Database },
]

const CATEGORY_ICON = Object.fromEntries(ACTIVITY_CATEGORIES.map((c) => [c.value, c.icon])) as Record<
  ActivityCategory,
  LucideIcon
>

/** Short mono reference per object, like a commit hash (`EXP-54` is the run id grammar used by result URLs). */
const REF_PREFIX: Record<ActivityItem['objectType'], string> = {
  environment: 'ENV',
  environment_run: 'SIM',
  simulation: 'SIM',
  experiment: 'EXP',
  forecast_task: 'FC',
  schedule: 'SCH',
  dataset: 'DS',
}

/** A forecast or optimisation run's result page, inside its own flow (never `/experiments`). */
export function runHref(id: number, kind: 'forecast' | 'optimisation', forecastTaskId?: number | null): string | null {
  if (kind === 'optimisation') return `/optimization/run/${id}`
  return forecastTaskId ? `/forecasting/${forecastTaskId}/result/${id}` : null
}

/** Where an entry leads. */
export function activityHref(item: ActivityItem): string | null {
  switch (item.objectType) {
    case 'environment':
      return `/environments/${item.objectId}`
    case 'environment_run':
      return item.environmentId ? `/environments/${item.environmentId}/visualization?runId=${item.objectId}` : null
    case 'simulation':
      return item.environmentId ? `/environments/${item.environmentId}/simulations?simulationId=${item.objectId}` : null
    case 'experiment':
      return runHref(item.objectId, item.category === 'optimisation' ? 'optimisation' : 'forecast', item.forecastTaskId)
        ?? `/experiments/${item.objectId}/results`
    case 'forecast_task':
      return `/forecasting/${item.objectId}`
    case 'schedule':
      return '/schedules'
    case 'dataset':
      return `${RESOURCE_HREF.datasets}?datasetId=${item.objectId}`
  }
}

/** Past-tense change, e.g. "ran optimisation", "updated environment". */
export function activityVerb(item: ActivityItem): string {
  switch (item.objectType) {
    case 'environment':
      return `${item.action} environment`
    case 'environment_run':
    case 'simulation':
      return 'ran experiment'
    case 'experiment':
      return item.category === 'optimisation' ? 'ran optimisation' : 'ran forecast'
    case 'forecast_task':
      return `${item.action} forecast`
    case 'schedule':
      return 'scheduled'
    case 'dataset':
      return 'uploaded dataset'
  }
}

function markerState(status: string | null): TimelineItemState {
  switch (status) {
    case 'failed':
      return 'error'
    case 'running':
    case 'queued':
    case 'pending':
      return 'active'
    case 'completed':
      return 'success'
    default:
      return 'default'
  }
}

/**
 * Timeline row: object link (+ status) as the title, "ref · who did what · where" as the description.
 * `compact` (dashboard rail) keeps only the object, actor and verb; the status shows as the marker dot.
 */
function toTimelineItem(item: ActivityItem, compact: boolean): TimelineItem {
  const Icon = CATEGORY_ICON[item.category]
  const href = activityHref(item)
  const where = item.environmentName && item.objectType !== 'environment' ? item.environmentName : null
  const context = [where, item.detail?.replace(/_/g, ' '), item.scheduleId && item.objectType === 'experiment' ? 'via schedule' : null]
    .filter(Boolean)
    .join(' · ')

  return {
    icon: <Icon />,
    state: markerState(item.status),
    time: (
      <time dateTime={item.occurredAt} title={formatDateTime(item.occurredAt)}>
        {compact ? formatRelativeTime(item.occurredAt) : formatTime(item.occurredAt)}
      </time>
    ),
    label: (
      <Text as="span" className="flex min-w-0 items-center gap-2">
        {href ? (
          <Link href={href} animation="none" variant="subtle" className="min-w-0 truncate font-medium text-(--text-default) hover:text-(--accent-text)">
            {item.objectName}
          </Link>
        ) : (
          <Text as="span" variant="inherit" truncate>
            {item.objectName}
          </Text>
        )}
        {item.status && !compact ? <Badge status={item.status} size="xs" className="shrink-0" /> : null}
      </Text>
    ),
    description: (
      <Text as="span" variant="inherit" className="flex min-w-0 flex-wrap items-baseline gap-x-1.5">
        {compact ? null : (
          <Text as="span" mono size="xs" tone="muted">
            {REF_PREFIX[item.objectType]}-{item.objectId}
          </Text>
        )}
        <Text as="span" variant="inherit">
          <Text as="span" variant="inherit" tone="default">
            {item.actorName ?? 'Someone'}
          </Text>{' '}
          {activityVerb(item)}
        </Text>
        {context && !compact ? (
          <Text as="span" variant="inherit" tone="muted" truncate className="min-w-0">
            · {context}
          </Text>
        ) : null}
      </Text>
    ),
  }
}

export interface ActivityTimelineProps {
  items: ActivityItem[]
  /** Dashboard rail: relative times ("5m ago"), no status badge, ref or context. The activity page shows clock times under day headings. */
  compact?: boolean
  className?: string
}

/** Activity entries as an icon timeline: category icon, status dot, object link, actor and context. */
export function ActivityTimeline({ items, compact = false, className }: ActivityTimelineProps) {
  return <Timeline variant="icon" items={items.map((item) => toTimelineItem(item, compact))} className={className} />
}
