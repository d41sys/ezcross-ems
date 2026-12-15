'use client'

import { useMemo, useState, type ReactNode } from 'react'
import {
  ArrowUpRight,
  Bell,
  BellOff,
  CalendarClock,
  Check,
  CheckCheck,
  CircleAlert,
  CircleCheck,
  UserPlus,
  type LucideIcon,
} from '@/components/ui/solar-icons'
import {
  Alert,
  Badge,
  BellWorkbenchIcon,
  Button,
  EmptyState,
  Link,
  Popover,
  PopoverContent,
  PopoverTrigger,
  Separator,
  Skeleton,
  Text,
  ToggleGroup,
  ToggleGroupItem,
  Tooltip,
  TooltipContent,
  TooltipTrigger,
  SlidingHighlight,
} from '@/components/ui'
import { formatRelativeTime } from '@/lib/formatters'
import { useNotifications, type Notification } from '@/hooks/use-notifications'

type NotificationFilter = 'all' | 'unread'

interface NotificationKind {
  icon: LucideIcon
  /** Colour of the bare icon: a small status mark, never a tile. */
  iconClass: string
}

const KIND_DEFAULT: NotificationKind = {
  icon: Bell,
  iconClass: 'text-(--text-soft)',
}

function notificationKind(type: string): NotificationKind {
  if (type.endsWith('.failed') || type === 'alert.run_failed' || type === 'alert.grid_limit_breach') {
    return { icon: CircleAlert, iconClass: 'text-(--danger-foreground)' }
  }
  if (type.startsWith('alert.')) {
    return { icon: CircleAlert, iconClass: 'text-(--warning-foreground)' }
  }
  if (type.endsWith('.completed')) {
    return { icon: CircleCheck, iconClass: 'text-(--success-foreground)' }
  }
  if (type.includes('invite')) {
    return { icon: UserPlus, iconClass: 'text-(--text-soft)' }
  }
  if (type.startsWith('schedule.')) {
    return { icon: CalendarClock, iconClass: 'text-(--text-soft)' }
  }
  return KIND_DEFAULT
}

function categoryLabel(type: string): string {
  const category = type.split('.')[0] ?? type
  return category.charAt(0).toUpperCase() + category.slice(1)
}

function notificationHref(notification: Notification): string | null {
  const href = notification.metadata.href
  return typeof href === 'string' && href.startsWith('/') ? href : null
}

const DAY_MS = 86_400_000

/** Groups newest-first notifications into Today / Yesterday / Earlier (local calendar days). */
function groupByDay(items: Notification[]): { label: string; items: Notification[] }[] {
  const startOfToday = new Date()
  startOfToday.setHours(0, 0, 0, 0)
  const todayMs = startOfToday.getTime()
  const groups = [
    { label: 'Today', items: [] as Notification[] },
    { label: 'Yesterday', items: [] as Notification[] },
    { label: 'Earlier', items: [] as Notification[] },
  ]
  for (const item of items) {
    const created = new Date(item.created_at).getTime()
    const index = created >= todayMs ? 0 : created >= todayMs - DAY_MS ? 1 : 2
    groups[index].items.push(item)
  }
  return groups.filter((group) => group.items.length > 0)
}

interface NotificationItemProps {
  notification: Notification
  onMarkRead: (id: number) => void
  onNavigate: () => void
}

function NotificationItem({ notification, onMarkRead, onNavigate }: NotificationItemProps) {
  const isUnread = !notification.read
  const href = notificationHref(notification)
  const { icon: Icon, iconClass } = notificationKind(notification.type)

  return (
    <li data-slot="notification-item" className="group/item relative">
      <Button
        variant="bare"
        size="bare"
        aria-label={`${notification.title}${isUnread ? ', unread' : ''}`}
        onClick={() => isUnread && onMarkRead(notification.id)}
        className="flex w-full items-start gap-3 whitespace-normal rounded-md px-3 py-2.5 text-left focus-visible:ring-inset focus-visible:ring-offset-0"
      >
        <Icon className={`mt-0.5 size-4 shrink-0 ${iconClass}`} aria-hidden="true" />
        <div className="flex min-w-0 flex-1 flex-col gap-0.5 pr-14">
          <Text
            size="sm"
            weight={isUnread ? 'medium' : 'normal'}
            tone={isUnread ? 'default' : 'soft'}
            leading="snug"
            className="line-clamp-2"
          >
            {notification.title}
          </Text>
          {notification.body && (
            <Text size="xs" tone="soft" leading="relaxed" className="line-clamp-2">
              {notification.body}
            </Text>
          )}
          <Text size="xs" tone="muted" className="mt-0.5 flex items-center gap-1.5 whitespace-nowrap">
            <Text as="span" size="xs" tone="muted">
              {categoryLabel(notification.type)}
            </Text>
            <Text as="span" size="xs" tone="muted" aria-hidden="true">
              ·
            </Text>
            <Text as="span" mono size="xs" tone="muted">
              {formatRelativeTime(notification.created_at)}
            </Text>
          </Text>
        </div>
      </Button>

      {isUnread && (
        <span
          aria-hidden="true"
          className="pointer-events-none absolute top-4 right-3 size-2 rounded-full bg-(--interactive-primary-bg) transition-opacity group-focus-within/item:opacity-0 group-hover/item:opacity-0"
        />
      )}

      <div className="pointer-events-none absolute top-2 right-2 flex items-center gap-0.5 opacity-0 transition-opacity duration-150 group-focus-within/item:pointer-events-auto group-focus-within/item:opacity-100 group-hover/item:pointer-events-auto group-hover/item:opacity-100 motion-reduce:transition-none [@media(hover:none)]:pointer-events-auto [@media(hover:none)]:opacity-100">
        {isUnread && (
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                variant="ghost"
                size="icon-sm"
                className="size-7"
                aria-label={`Mark "${notification.title}" as read`}
                onClick={() => onMarkRead(notification.id)}
              >
                <Check aria-hidden="true" />
              </Button>
            </TooltipTrigger>
            <TooltipContent>Mark as read</TooltipContent>
          </Tooltip>
        )}
        {href && (
          <Tooltip>
            <TooltipTrigger asChild>
              <Button asChild variant="ghost" size="icon-sm" className="size-7">
                <Link
                  href={href}
                  animation="none"
                  aria-label={`Open "${notification.title}"`}
                  onClick={() => {
                    if (isUnread) onMarkRead(notification.id)
                    onNavigate()
                  }}
                >
                  <ArrowUpRight aria-hidden="true" />
                </Link>
              </Button>
            </TooltipTrigger>
            <TooltipContent>Open</TooltipContent>
          </Tooltip>
        )}
      </div>
    </li>
  )
}

function NotificationListSkeleton() {
  return (
    <div className="flex flex-col gap-1 p-2" aria-busy="true" aria-label="Loading notifications">
      {[0, 1, 2].map((row) => (
        <div key={row} className="flex items-start gap-3 px-3 py-2.5">
          <Skeleton className="size-7 shrink-0 rounded-md" />
          <div className="flex flex-1 flex-col gap-1.5">
            <Skeleton className="h-3.5 w-3/4 rounded" />
            <Skeleton className="h-3 w-full rounded" />
            <Skeleton className="h-2.5 w-24 rounded" />
          </div>
        </div>
      ))}
    </div>
  )
}

export function NotificationBell() {
  const { notifications, unreadCount, loading, error, markAsRead, markAllRead } =
    useNotifications()
  const [open, setOpen] = useState(false)
  const [filter, setFilter] = useState<NotificationFilter>('all')

  const visible = useMemo(
    () => (filter === 'unread' ? notifications.filter((n) => !n.read) : notifications),
    [filter, notifications],
  )
  const groups = useMemo(() => groupByDay(visible), [visible])

  const triggerLabel =
    unreadCount > 0 ? `Notifications, ${unreadCount} unread` : 'Notifications, none unread'

  let body: ReactNode
  if (error) {
    body = (
      <div className="p-3">
        <Alert variant="danger" description={error} />
      </div>
    )
  } else if (loading) {
    body = <NotificationListSkeleton />
  } else if (visible.length === 0) {
    body =
      filter === 'unread' && notifications.length > 0 ? (
        <EmptyState
          size="compact"
          icon={<CheckCheck aria-hidden="true" />}
          title="You're all caught up"
          description="No unread updates. Switch to All to see earlier notifications."
        />
      ) : (
        <EmptyState
          size="compact"
          icon={<BellOff aria-hidden="true" />}
          title="No notifications yet"
          description="Simulation, forecast and optimisation run updates appear here."
        />
      )
  } else {
    body = (
      <div className="relative isolate flex flex-col gap-3 p-2">
        {/* One hover box glides between notifications across every day group. */}
        <SlidingHighlight items="[data-slot=notification-item]" className="rounded-md bg-(--surface-hover)" />
        {groups.map((group) => (
          <section key={group.label} aria-label={group.label} className="flex flex-col gap-0.5">
            <Text variant="eyebrow" tone="muted" className="px-3 pt-1 pb-1">
              {group.label}
            </Text>
            <ul className="flex flex-col gap-0.5">
              {group.items.map((n) => (
                <NotificationItem
                  key={n.id}
                  notification={n}
                  onMarkRead={markAsRead}
                  onNavigate={() => setOpen(false)}
                />
              ))}
            </ul>
          </section>
        ))}
      </div>
    )
  }

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          variant="ghost"
          size="icon-sm"
          className="relative size-7 rounded-sm border border-transparent text-(--text-soft) hover:border-(--border-default) hover:bg-(--surface-bg) hover:text-(--text-default)"
          aria-label={triggerLabel}
        >
          <BellWorkbenchIcon className="size-3.5" aria-hidden="true" />
          {unreadCount > 0 && (
            <Badge
              variant="danger"
              size="xs"
              mono
              aria-hidden="true"
              className="absolute -right-1 -top-1 h-4 min-w-4 justify-center px-1 leading-none"
            >
              {unreadCount > 99 ? '99+' : unreadCount}
            </Badge>
          )}
        </Button>
      </PopoverTrigger>
      <PopoverContent
        align="end"
        aria-label="Notifications"
        className="flex w-[min(26rem,calc(100dvw-1rem))] flex-col rounded-lg p-0 shadow-none"
      >
        <div className="flex items-center justify-between gap-3 px-4 pt-3.5 pb-3">
          <div className="flex min-w-0 items-center gap-2">
            <Text as="h2" size="sm" weight="semibold" leading="snug">
              Notifications
            </Text>
            {unreadCount > 0 && (
              <Badge variant="brand" size="xs" mono>
                {unreadCount > 99 ? '99+' : unreadCount} new
              </Badge>
            )}
          </div>
          <Button
            variant="ghost"
            size="sm"
            onClick={markAllRead}
            disabled={unreadCount === 0}
            className="h-7 shrink-0 gap-1.5 px-2"
          >
            <CheckCheck className="size-3.5" aria-hidden="true" />
            Mark all read
          </Button>
        </div>
        <div className="px-4 pb-3">
          <ToggleGroup
            type="single"
            size="sm"
            equalWidth
            value={filter}
            onValueChange={(value) => value && setFilter(value as NotificationFilter)}
            aria-label="Filter notifications"
          >
            <ToggleGroupItem value="all">All</ToggleGroupItem>
            <ToggleGroupItem value="unread" className="gap-1.5">
              Unread
              {unreadCount > 0 && (
                <Text as="span" mono size="xs" tone="muted">
                  {unreadCount}
                </Text>
              )}
            </ToggleGroupItem>
          </ToggleGroup>
        </div>
        <Separator />
        <div className="max-h-[min(28rem,65dvh)] overflow-y-auto">{body}</div>
        <Separator />
        <div className="flex items-center justify-between px-4 py-2.5">
          <Link
            href="/dashboard/alerts"
            animation="none"
            onClick={() => setOpen(false)}
            className="inline-flex items-center gap-1.5 text-xs font-medium text-(--accent-text) hover:underline"
          >
            Manage Alert Rules
            <ArrowUpRight className="size-3.5" aria-hidden="true" />
          </Link>
        </div>
      </PopoverContent>
    </Popover>
  )
}
